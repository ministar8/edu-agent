"""
概念与考纲知识点 MCP Server（端口 8002）。
提供 408 考纲知识点检索、树形目录查询、知识点关联真题查询工具（纯 MySQL，不含 RAG）。
"""

from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlparse

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import mysql.connector
import uvicorn
from config import Config
from create_logger import logger
from python_a2a import FastMCP, create_fastapi_app
from utils.format import DateEncoder, default_encoder

conf = Config()


class ConceptService:
    """考纲知识点查询服务（对接 edu.knowledge_points / question_knowledge_map）"""

    def __init__(self):
        self._conn = None

    def _get_conn(self):
        if self._conn is None or not self._conn.is_connected():
            self._conn = mysql.connector.connect(**conf.get_mysql_config())
        else:
            self._conn.ping(reconnect=True)
        return self._conn

    def _query(self, sql: str, params: list | None = None) -> str:
        try:
            conn = self._get_conn()
            cursor = conn.cursor(dictionary=True)
            cursor.execute(sql, params or [])
            rows = cursor.fetchall()
            cursor.close()
            for row in rows:
                for k, v in row.items():
                    if isinstance(v, (date, datetime, timedelta, Decimal)):
                        row[k] = default_encoder(v)
            if not rows:
                return json.dumps(
                    {"status": "no_data", "message": "未查到匹配的知识点记录。"},
                    ensure_ascii=False,
                )
            return json.dumps(
                {"status": "success", "count": len(rows), "data": rows},
                cls=DateEncoder,
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"知识点查询失败: {e}")
            return json.dumps(
                {"status": "error", "message": f"数据库查询失败：{e}"},
                ensure_ascii=False,
            )

    def search_knowledge_points(
        self,
        keyword: str,
        subject: str | None = None,
        node_kind: str | None = None,
        limit: int = 10,
    ) -> str:
        """按名称、编码、别名或标签检索 408 知识点"""
        logger.info(
            f"检索知识点: keyword={keyword}, subject={subject}, node_kind={node_kind}"
        )
        like = f"%{keyword}%"
        sql = (
            "SELECT kp_id, name, subject, parent_id, level, node_kind, kp_type, "
            "importance, typical_question_types, aliases, tags, status "
            "FROM knowledge_points "
            "WHERE status = 'active' AND ("
            "kp_id LIKE %s OR name LIKE %s OR "
            "CAST(aliases AS CHAR) LIKE %s OR CAST(tags AS CHAR) LIKE %s"
            ")"
        )
        params: list = [like, like, like, like]
        if subject:
            sql += " AND subject = %s"
            params.append(subject.lower())
        if node_kind:
            sql += " AND node_kind = %s"
            params.append(node_kind.lower())
        sql += " ORDER BY level ASC, kp_id ASC LIMIT %s"
        params.append(max(1, min(int(limit), 50)))
        return self._query(sql, params)

    def get_knowledge_tree(
        self, subject: str, parent_id: str | None = None
    ) -> str:
        """查询指定科目的知识点层级结构（传 parent_id 查子节点，不传查一级/二级目录）"""
        logger.info(f"查询知识点树: subject={subject}, parent_id={parent_id}")
        if parent_id:
            sql = (
                "SELECT kp_id, name, subject, parent_id, level, node_kind, kp_type, importance "
                "FROM knowledge_points "
                "WHERE status = 'active' AND subject = %s AND parent_id = %s "
                "ORDER BY kp_id ASC"
            )
            params = [subject.lower(), parent_id]
        else:
            sql = (
                "SELECT kp_id, name, subject, parent_id, level, node_kind, kp_type, importance "
                "FROM knowledge_points "
                "WHERE status = 'active' AND subject = %s AND level <= 3 "
                "ORDER BY level ASC, kp_id ASC"
            )
            params = [subject.lower()]
        return self._query(sql, params)

    def get_kp_related_questions(self, kp_id: str, limit: int = 10) -> str:
        """查询考查指定知识点的真题/练习题索引"""
        logger.info(f"查询知识点关联题目: kp_id={kp_id}, limit={limit}")
        sql = (
            "SELECT q.question_id, q.source_type, q.exam_year, q.subject, "
            "q.question_type, q.difficulty, q.score, q.has_figure, m.is_primary "
            "FROM question_knowledge_map m "
            "JOIN questions q ON m.question_id = q.question_id "
            "WHERE m.kp_id = %s AND q.status = 1 "
            "ORDER BY q.exam_year DESC, q.question_id ASC LIMIT %s"
        )
        return self._query(sql, [kp_id, max(1, min(int(limit), 50))])


def create_concept_mcp_server():
    concept_mcp = FastMCP(name="ConceptTools")
    service = ConceptService()

    @concept_mcp.tool(
        name="search_knowledge_points",
        description=(
            "按关键词检索 408 考纲知识点（匹配名称、kp_id、别名、标签）。"
            "参数：keyword(关键词), subject(可选: ds/co/os/cn), "
            "node_kind(可选: subject/domain/topic/point), limit(默认10)"
        ),
    )
    def search_knowledge_points(
        keyword: str,
        subject: str | None = None,
        node_kind: str | None = None,
        limit: int = 10,
    ) -> str:
        return service.search_knowledge_points(keyword, subject, node_kind, limit)

    @concept_mcp.tool(
        name="get_knowledge_tree",
        description=(
            "查询 408 指定科目的知识点目录树。"
            "参数：subject(ds/co/os/cn), parent_id(可选，不传返回前3层结构)"
        ),
    )
    def get_knowledge_tree(subject: str, parent_id: str | None = None) -> str:
        return service.get_knowledge_tree(subject, parent_id)

    @concept_mcp.tool(
        name="get_kp_related_questions",
        description=(
            "查询考查某个知识点 kp_id 的历年真题与练习题索引。"
            "参数：kp_id(如 os.process.pv), limit(默认10)"
        ),
    )
    def get_kp_related_questions(kp_id: str, limit: int = 10) -> str:
        return service.get_kp_related_questions(kp_id, limit)

    parsed = urlparse(conf.mcp_urls["concept"])
    port = parsed.port or 8002
    logger.info(f"启动概念与考纲 MCP 服务: http://127.0.0.1:{port}/mcp")
    app = create_fastapi_app(concept_mcp)
    uvicorn.run(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    create_concept_mcp_server()
