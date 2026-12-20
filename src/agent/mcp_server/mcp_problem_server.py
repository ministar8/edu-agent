"""
题库、批改与 408 确定性计算 MCP Server（端口 8001）。
包含两类工具：
1. 纯 Python 确定性计算工具（零数据库依赖）：
   - IEEE 754 浮点数编码/解码（float32 / float64）
   - 进制转换与原码/反码/补码/移码计算
   - CIDR / 子网划分计算
   - Cache 映射与主存地址拆分计算
2. 题库与批改持久化工具（对接 edu.questions / attempt_records / wrong_questions / knowledge_mastery）
"""

from __future__ import annotations

import ipaddress
import json
import math
import os
import struct
import sys
import uuid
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


# ==================== 纯 Python 408 确定性计算工具 ====================


def calc_ieee754(value_or_hex: str, precision: str = "float32") -> str:
    """IEEE 754 浮点数十进制与十六进制/二进制双向转换（支持 float32 / float64）"""
    try:
        raw = str(value_or_hex).strip()
        is_64 = precision.lower() in ("float64", "double", "64")
        fmt = ">d" if is_64 else ">f"
        exp_bits = 11 if is_64 else 8
        bias = 1023 if is_64 else 127
        total_bits = 64 if is_64 else 32

        if raw.lower().startswith("0x"):
            hex_str = raw[2:].replace("_", "").replace(" ", "")
            expected_hex_len = total_bits // 4
            if len(hex_str) > expected_hex_len:
                return json.dumps(
                    {
                        "status": "error",
                        "message": f"十六进制长度超出 {precision}（最多 {expected_hex_len} 位）",
                    },
                    ensure_ascii=False,
                )
            hex_str = hex_str.zfill(expected_hex_len)
            b = bytes.fromhex(hex_str)
            val = struct.unpack(fmt, b)[0]
            mode = "hex_to_decimal"
        else:
            val = float(raw)
            b = struct.pack(fmt, val)
            mode = "decimal_to_hex"

        bits = "".join(f"{byte:08b}" for byte in b)
        sign_bit = bits[0]
        exp_str = bits[1 : 1 + exp_bits]
        frac_str = bits[1 + exp_bits :]
        exp_val = int(exp_str, 2)

        if exp_val == 0 and int(frac_str, 2) == 0:
            category = "zero"
            true_exp = None
        elif exp_val == 0:
            category = "subnormal"
            true_exp = 1 - bias
        elif exp_val == (1 << exp_bits) - 1:
            category = "infinity" if int(frac_str, 2) == 0 else "NaN"
            true_exp = None
        else:
            category = "normal"
            true_exp = exp_val - bias

        return json.dumps(
            {
                "status": "success",
                "mode": mode,
                "precision": "float64" if is_64 else "float32",
                "decimal_value": str(val),
                "hex": "0x" + b.hex().upper(),
                "binary": f"{sign_bit} {exp_str} {frac_str}",
                "sign_bit": int(sign_bit),
                "exponent_bits": exp_str,
                "biased_exponent": exp_val,
                "bias": bias,
                "true_exponent": true_exp,
                "fraction_bits": frac_str,
                "category": category,
            },
            ensure_ascii=False,
        )
    except Exception as e:
        return json.dumps(
            {"status": "error", "message": f"IEEE 754 计算失败：{e}"},
            ensure_ascii=False,
        )


def calc_radix_and_complement(value: int, bits: int = 8) -> str:
    """计算定点数在指定位宽下的原码、反码、补码、移码及十六进制表示"""
    try:
        n = int(value)
        w = int(bits)
        if w < 2 or w > 64:
            return json.dumps(
                {"status": "error", "message": "位宽 bits 应在 2 到 64 之间"},
                ensure_ascii=False,
            )

        min_comp = -(1 << (w - 1))
        max_comp = (1 << (w - 1)) - 1
        if n < min_comp or n > max_comp:
            return json.dumps(
                {
                    "status": "error",
                    "message": f"{w} 位补码表示范围为 [{min_comp}, {max_comp}]，输入 {n} 溢出",
                },
                ensure_ascii=False,
            )

        mask = (1 << w) - 1
        comp_int = n & mask
        twos_comp = f"{comp_int:0{w}b}"
        bias_int = comp_int ^ (1 << (w - 1))
        excess_code = f"{bias_int:0{w}b}"

        if n == min_comp:
            sign_mag = f"无（{w} 位原码无法表示 {min_comp}）"
            ones_comp = f"无（{w} 位反码无法表示 {min_comp}）"
        elif n >= 0:
            sign_mag = f"{n:0{w}b}"
            ones_comp = sign_mag
        else:
            mag = abs(n)
            sign_mag = "1" + f"{mag:0{w - 1}b}"
            ones_comp = "1" + "".join("1" if c == "0" else "0" for c in f"{mag:0{w - 1}b}")

        hex_len = math.ceil(w / 4)
        return json.dumps(
            {
                "status": "success",
                "decimal": n,
                "bits": w,
                "sign_magnitude_原码": sign_mag,
                "ones_complement_反码": ones_comp,
                "twos_complement_补码": twos_comp,
                "twos_complement_hex": f"0x{comp_int:0{hex_len}X}",
                "excess_code_移码": excess_code,
            },
            ensure_ascii=False,
        )
    except Exception as e:
        return json.dumps(
            {"status": "error", "message": f"机器数计算失败：{e}"},
            ensure_ascii=False,
        )


def calc_cidr_subnet(cidr: str, new_prefix: int | None = None) -> str:
    """计算 IPv4 CIDR 网络号、广播地址、掩码、可用主机范围，并支持按新前缀长度划分子网"""
    try:
        net = ipaddress.IPv4Network(cidr.strip(), strict=False)
        hosts = list(net.hosts()) if net.num_addresses <= 4 else None
        if net.prefixlen <= 30:
            first_host = str(net.network_address + 1)
            last_host = str(net.broadcast_address - 1)
            usable_hosts = net.num_addresses - 2
        else:
            first_host = str(hosts[0]) if hosts else None
            last_host = str(hosts[-1]) if hosts else None
            usable_hosts = len(hosts) if hosts is not None else 0

        result: dict = {
            "status": "success",
            "input": cidr.strip(),
            "network": str(net),
            "network_address": str(net.network_address),
            "broadcast_address": str(net.broadcast_address),
            "netmask": str(net.netmask),
            "prefix_length": net.prefixlen,
            "total_addresses": net.num_addresses,
            "usable_hosts": usable_hosts,
            "first_usable_host": first_host,
            "last_usable_host": last_host,
        }

        if new_prefix is not None:
            np = int(new_prefix)
            if np < net.prefixlen or np > 32:
                return json.dumps(
                    {
                        "status": "error",
                        "message": f"新前缀长度 {np} 必须满足 {net.prefixlen} <= new_prefix <= 32",
                    },
                    ensure_ascii=False,
                )
            subnets = list(net.subnets(new_prefix=np))
            result["subnet_count"] = len(subnets)
            result["subnets_preview"] = [str(s) for s in subnets[:16]]
            if len(subnets) > 16:
                result["subnets_truncated"] = True

        return json.dumps(result, ensure_ascii=False)
    except Exception as e:
        return json.dumps(
            {"status": "error", "message": f"CIDR 计算失败：{e}"},
            ensure_ascii=False,
        )


def calc_cache_mapping(
    address_bits: int,
    cache_size_bytes: int,
    block_size_bytes: int,
    associativity: int = 1,
) -> str:
    """计算 Cache 主存地址划分（Tag / Set Index / Block Offset 位数与总组数/总行数）"""
    try:
        addr_b = int(address_bits)
        cache_b = int(cache_size_bytes)
        block_b = int(block_size_bytes)
        assoc = int(associativity)

        if block_b <= 0 or cache_b <= 0 or assoc <= 0:
            raise ValueError("容量、块大小与相联度必须为正整数")
        if cache_b % block_b != 0:
            raise ValueError("Cache 总容量必须能被块大小整除")
        total_lines = cache_b // block_b
        if total_lines % assoc != 0:
            raise ValueError("Cache 总行数必须能被相联度整除")

        num_sets = total_lines // assoc
        offset_bits = int(math.log2(block_b))
        if (1 << offset_bits) != block_b:
            raise ValueError("块大小必须为 2 的幂")
        index_bits = int(math.log2(num_sets))
        if (1 << index_bits) != num_sets:
            raise ValueError("组数必须为 2 的幂")
        tag_bits = addr_b - index_bits - offset_bits
        if tag_bits < 0:
            raise ValueError("地址总位数不足以容纳组号与块内偏移")

        if assoc == 1:
            mapping_type = "直接映射 (Direct-Mapped)"
        elif num_sets == 1:
            mapping_type = "全相联映射 (Fully-Associative)"
        else:
            mapping_type = f"{assoc}-路组相联映射 ({assoc}-Way Set-Associative)"

        return json.dumps(
            {
                "status": "success",
                "mapping_type": mapping_type,
                "address_bits": addr_b,
                "total_lines": total_lines,
                "num_sets": num_sets,
                "tag_bits": tag_bits,
                "index_bits": index_bits,
                "offset_bits": offset_bits,
            },
            ensure_ascii=False,
        )
    except Exception as e:
        return json.dumps(
            {"status": "error", "message": f"Cache 地址划分计算失败：{e}"},
            ensure_ascii=False,
        )


# ==================== 题库与批改数据库服务 ====================


class ProblemService:
    """题库检索、自定义题保存、作答记录与自动批改服务"""

    def __init__(self):
        self._conn = None

    def _get_conn(self):
        if self._conn is None or not self._conn.is_connected():
            self._conn = mysql.connector.connect(**conf.get_mysql_config())
        else:
            self._conn.ping(reconnect=True)
        return self._conn

    @staticmethod
    def _serialize_rows(rows: list[dict]) -> list[dict]:
        for row in rows:
            for k, v in row.items():
                if isinstance(v, (date, datetime, timedelta, Decimal)):
                    row[k] = default_encoder(v)
        return rows

    def _ensure_user(self, cursor, user_id: str):
        cursor.execute(
            "INSERT IGNORE INTO users (user_id, username, nickname) VALUES (%s, %s, %s)",
            (user_id, user_id, user_id),
        )

    def _update_mastery_and_wrong(
        self,
        cursor,
        user_id: str,
        question_id: str,
        is_correct: int,
        error_reason: str | None = None,
    ):
        """根据一次作答结果联动更新 knowledge_mastery 与 wrong_questions"""
        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # 1. 查找关联知识点
        cursor.execute(
            "SELECT kp_id FROM question_knowledge_map WHERE question_id = %s",
            (question_id,),
        )
        kp_ids = [r[0] for r in cursor.fetchall()]
        if not kp_ids:
            cursor.execute(
                "SELECT primary_kp FROM questions WHERE question_id = %s AND primary_kp IS NOT NULL",
                (question_id,),
            )
            row = cursor.fetchone()
            if row and row[0]:
                kp_ids = [row[0]]

        correct_inc = 1 if is_correct == 1 else 0
        wrong_inc = 0 if is_correct == 1 else 1
        for kp_id in kp_ids:
            cursor.execute(
                """
                INSERT INTO knowledge_mastery
                    (user_id, kp_id, mastery_score, practice_count, correct_count, wrong_count, last_practiced_at)
                VALUES (%s, %s, %s, 1, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    practice_count = practice_count + 1,
                    correct_count = correct_count + VALUES(correct_count),
                    wrong_count = wrong_count + VALUES(wrong_count),
                    mastery_score = ROUND(
                        ((correct_count + VALUES(correct_count)) * 100.0)
                        / (practice_count + 1),
                        2
                    ),
                    last_practiced_at = VALUES(last_practiced_at)
                """,
                (
                    user_id,
                    kp_id,
                    100.0 if is_correct == 1 else (50.0 if is_correct == 2 else 0.0),
                    correct_inc,
                    wrong_inc,
                    now_str,
                ),
            )

        # 2. 答错或部分正确自动加入/更新错题本
        if is_correct in (0, 2):
            next_review = (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")
            cursor.execute(
                """
                INSERT INTO wrong_questions
                    (user_id, question_id, error_reason, wrong_count, correct_streak,
                     mastery_status, interval_days, next_review_at, last_wrong_at)
                VALUES (%s, %s, %s, 1, 0, 'new', 1, %s, %s)
                ON DUPLICATE KEY UPDATE
                    error_reason = COALESCE(VALUES(error_reason), error_reason),
                    wrong_count = wrong_count + 1,
                    correct_streak = 0,
                    mastery_status = 'reviewing',
                    interval_days = 1,
                    next_review_at = VALUES(next_review_at),
                    last_wrong_at = VALUES(last_wrong_at)
                """,
                (user_id, question_id, error_reason, next_review, now_str),
            )

    def query_questions(
        self,
        subject: str | None = None,
        question_type: str | None = None,
        difficulty: str | None = None,
        exam_year: int | None = None,
        kp_id: str | None = None,
        limit: int = 5,
    ) -> str:
        """按条件筛选题库题目"""
        try:
            conn = self._get_conn()
            cursor = conn.cursor(dictionary=True)
            params: list = []
            if kp_id:
                sql = (
                    "SELECT q.question_id, q.source_type, q.exam_year, q.subject, "
                    "q.question_type, q.difficulty, q.score, q.primary_kp, q.stem, q.options "
                    "FROM questions q "
                    "JOIN question_knowledge_map m ON q.question_id = m.question_id "
                    "WHERE q.status = 1 AND m.kp_id = %s"
                )
                params.append(kp_id)
            else:
                sql = (
                    "SELECT question_id, source_type, exam_year, subject, "
                    "question_type, difficulty, score, primary_kp, stem, options "
                    "FROM questions WHERE status = 1"
                )

            if subject:
                sql += " AND subject = %s" if not kp_id else " AND q.subject = %s"
                params.append(subject.lower())
            if question_type:
                sql += " AND question_type = %s" if not kp_id else " AND q.question_type = %s"
                params.append(question_type.lower())
            if difficulty:
                sql += " AND difficulty = %s" if not kp_id else " AND q.difficulty = %s"
                params.append(difficulty.lower())
            if exam_year:
                sql += " AND exam_year = %s" if not kp_id else " AND q.exam_year = %s"
                params.append(int(exam_year))

            sql += " ORDER BY exam_year DESC, question_id ASC LIMIT %s"
            params.append(max(1, min(int(limit), 20)))

            cursor.execute(sql, params)
            rows = self._serialize_rows(cursor.fetchall())
            cursor.close()
            if not rows:
                return json.dumps(
                    {"status": "no_data", "message": "题库中暂无符合条件的题目。"},
                    ensure_ascii=False,
                )
            return json.dumps(
                {"status": "success", "count": len(rows), "data": rows},
                cls=DateEncoder,
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"查询题目失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def get_question_detail(self, question_id: str) -> str:
        """获取单道题目的完整信息（含标准答案与解析）"""
        try:
            conn = self._get_conn()
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT * FROM questions WHERE question_id = %s",
                (question_id,),
            )
            row = cursor.fetchone()
            cursor.close()
            if not row:
                return json.dumps(
                    {"status": "no_data", "message": f"未找到题目 {question_id}。"},
                    ensure_ascii=False,
                )
            self._serialize_rows([row])
            return json.dumps(
                {"status": "success", "data": row}, cls=DateEncoder, ensure_ascii=False
            )
        except Exception as e:
            logger.error(f"获取题目详情失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def save_custom_question(
        self,
        subject: str,
        question_type: str,
        stem: str,
        standard_answer: str,
        explanation: str = "",
        difficulty: str = "medium",
        answer_key: str | None = None,
        source_type: str = "ai_generated",
        user_id: str | None = None,
        batch_id: str | None = None,
        primary_kp: str | None = None,
    ) -> str:
        """将 AI 生成或用户录入的题目保存到 questions 表，返回生成的 question_id"""
        try:
            prefix = "gen" if source_type == "ai_generated" else "custom"
            qid = f"{prefix}-{uuid.uuid4().hex[:10]}"
            uid = user_id or conf.default_user_id

            conn = self._get_conn()
            cursor = conn.cursor()
            self._ensure_user(cursor, uid)
            cursor.execute(
                """
                INSERT INTO questions (
                    question_id, source_type, batch_id, subject, question_type,
                    difficulty, primary_kp, answer_key, stem, standard_answer,
                    explanation, created_by
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                (
                    qid,
                    source_type,
                    batch_id,
                    subject.lower(),
                    question_type.lower(),
                    difficulty.lower(),
                    primary_kp,
                    answer_key.upper() if answer_key else None,
                    stem,
                    standard_answer,
                    explanation,
                    uid,
                ),
            )
            if primary_kp:
                cursor.execute(
                    "INSERT IGNORE INTO question_knowledge_map (question_id, kp_id, is_primary) "
                    "VALUES (%s, %s, 1)",
                    (qid, primary_kp),
                )
            conn.commit()
            cursor.close()
            return json.dumps(
                {"status": "success", "question_id": qid, "batch_id": batch_id},
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"保存题目失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def grade_choice_question(
        self,
        question_id: str,
        user_answer: str,
        user_id: str | None = None,
        session_id: str | None = None,
        time_spent_sec: int | None = None,
    ) -> str:
        """自动批改单选题，写入 attempt_records，并联动更新掌握度与错题本"""
        try:
            uid = user_id or conf.default_user_id
            conn = self._get_conn()
            cursor = conn.cursor(dictionary=True)
            cursor.execute(
                "SELECT question_id, answer_key, standard_answer, explanation, score "
                "FROM questions WHERE question_id = %s",
                (question_id,),
            )
            q = cursor.fetchone()
            if not q:
                cursor.close()
                return json.dumps(
                    {"status": "no_data", "message": f"题库中未找到题目 {question_id}"},
                    ensure_ascii=False,
                )

            expected = (q.get("answer_key") or q.get("standard_answer") or "").strip().upper()
            actual = user_answer.strip().upper()
            if not expected:
                cursor.close()
                return json.dumps(
                    {"status": "error", "message": f"题目 {question_id} 缺少标准选项答案"},
                    ensure_ascii=False,
                )

            is_correct = 1 if actual == expected else 0
            max_score = float(q["score"]) if q.get("score") is not None else 2.0
            score = max_score if is_correct else 0.0
            feedback = (
                f"回答正确（{expected}）。"
                if is_correct
                else f"回答错误，你的答案是 {actual}，正确答案是 {expected}。"
            )

            w_cursor = conn.cursor()
            self._ensure_user(w_cursor, uid)
            w_cursor.execute(
                """
                INSERT INTO attempt_records (
                    user_id, session_id, question_id, user_answer, is_correct,
                    score, max_score, time_spent_sec, grading_mode, feedback
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'auto', %s)
                """,
                (
                    uid,
                    session_id,
                    question_id,
                    actual,
                    is_correct,
                    score,
                    max_score,
                    time_spent_sec,
                    feedback,
                ),
            )
            self._update_mastery_and_wrong(w_cursor, uid, question_id, is_correct)
            conn.commit()
            w_cursor.close()
            cursor.close()

            return json.dumps(
                {
                    "status": "success",
                    "question_id": question_id,
                    "is_correct": bool(is_correct),
                    "user_answer": actual,
                    "correct_answer": expected,
                    "score": score,
                    "max_score": max_score,
                    "added_to_wrong_book": not bool(is_correct),
                    "explanation": q.get("explanation") or "",
                },
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"自动批改失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)

    def record_attempt(
        self,
        question_id: str,
        user_answer: str,
        is_correct: int,
        score: float | None = None,
        max_score: float | None = None,
        error_reason: str | None = None,
        feedback: str | None = None,
        user_id: str | None = None,
        session_id: str | None = None,
        batch_id: str | None = None,
    ) -> str:
        """记录主观题/综合题批改结果（is_correct: 0错/1对/2部分对），联动更新掌握度与错题本"""
        try:
            uid = user_id or conf.default_user_id
            conn = self._get_conn()
            cursor = conn.cursor()
            self._ensure_user(cursor, uid)
            cursor.execute(
                """
                INSERT INTO attempt_records (
                    user_id, session_id, question_id, batch_id, user_answer,
                    is_correct, score, max_score, grading_mode, error_reason, feedback
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, 'llm', %s, %s)
                """,
                (
                    uid,
                    session_id,
                    question_id,
                    batch_id,
                    user_answer,
                    int(is_correct),
                    score,
                    max_score,
                    error_reason,
                    feedback,
                ),
            )
            self._update_mastery_and_wrong(
                cursor, uid, question_id, int(is_correct), error_reason=error_reason
            )
            conn.commit()
            cursor.close()
            return json.dumps(
                {
                    "status": "success",
                    "question_id": question_id,
                    "is_correct": int(is_correct),
                    "added_to_wrong_book": int(is_correct) in (0, 2),
                },
                ensure_ascii=False,
            )
        except Exception as e:
            logger.error(f"记录作答失败: {e}")
            return json.dumps({"status": "error", "message": str(e)}, ensure_ascii=False)


def create_problem_mcp_server():
    problem_mcp = FastMCP(name="ProblemTools")
    service = ProblemService()

    # ---- 408 确定性计算工具 ----
    @problem_mcp.tool(
        name="calc_ieee754",
        description=(
            "精确计算 IEEE 754 浮点数编码与解码（支持十进制转十六进制/二进制，或 0x 十六进制转十进制）。"
            "参数：value_or_hex(如 '-12.375' 或 '0xC1460000'), precision('float32' 或 'float64')"
        ),
    )
    def tool_calc_ieee754(value_or_hex: str, precision: str = "float32") -> str:
        return calc_ieee754(value_or_hex, precision)

    @problem_mcp.tool(
        name="calc_radix_and_complement",
        description=(
            "精确计算定点整数在指定位宽下的原码、反码、补码、移码及十六进制表示。"
            "参数：value(整数，如 -19), bits(位宽，默认 8)"
        ),
    )
    def tool_calc_radix_and_complement(value: int, bits: int = 8) -> str:
        return calc_radix_and_complement(value, bits)

    @problem_mcp.tool(
        name="calc_cidr_subnet",
        description=(
            "精确计算 IPv4 CIDR 网络地址、广播地址、子网掩码、可用主机范围，并支持划分子网。"
            "参数：cidr(如 '192.168.1.0/24'), new_prefix(可选，如 26)"
        ),
    )
    def tool_calc_cidr_subnet(cidr: str, new_prefix: int | None = None) -> str:
        return calc_cidr_subnet(cidr, new_prefix)

    @problem_mcp.tool(
        name="calc_cache_mapping",
        description=(
            "精确计算 Cache 主存地址划分（Tag/Set Index/Block Offset 位数与总组数/行数）。"
            "参数：address_bits(地址位数，如 32), cache_size_bytes(Cache容量字节数), "
            "block_size_bytes(块大小字节数), associativity(相联度，1表示直接映射)"
        ),
    )
    def tool_calc_cache_mapping(
        address_bits: int,
        cache_size_bytes: int,
        block_size_bytes: int,
        associativity: int = 1,
    ) -> str:
        return calc_cache_mapping(
            address_bits, cache_size_bytes, block_size_bytes, associativity
        )

    # ---- 题库与批改工具 ----
    @problem_mcp.tool(
        name="query_questions",
        description=(
            "按科目/题型/难度/年份/知识点查询 408 题库。"
            "参数：subject(可选: ds/co/os/cn/cross), question_type(可选: choice/fill/short_answer/comprehensive), "
            "difficulty(可选: basic/medium/hard), exam_year(可选), kp_id(可选), limit(默认5)"
        ),
    )
    def tool_query_questions(
        subject: str | None = None,
        question_type: str | None = None,
        difficulty: str | None = None,
        exam_year: int | None = None,
        kp_id: str | None = None,
        limit: int = 5,
    ) -> str:
        return service.query_questions(
            subject, question_type, difficulty, exam_year, kp_id, limit
        )

    @problem_mcp.tool(
        name="get_question_detail",
        description="按 question_id（如 '2019-Q11'）获取题目完整信息、标准答案与解析。",
    )
    def tool_get_question_detail(question_id: str) -> str:
        return service.get_question_detail(question_id)

    @problem_mcp.tool(
        name="save_custom_question",
        description=(
            "保存 AI 生成的练习题或用户自定义题目到题库，返回 question_id。"
            "参数：subject(ds/co/os/cn/cross), question_type(choice/fill/short_answer/comprehensive), "
            "stem(题干), standard_answer(标准答案), explanation(解析), difficulty(basic/medium/hard), "
            "answer_key(选择题字母，可选), source_type('ai_generated'/'custom'), user_id(可选), batch_id(可选), primary_kp(可选)"
        ),
    )
    def tool_save_custom_question(
        subject: str,
        question_type: str,
        stem: str,
        standard_answer: str,
        explanation: str = "",
        difficulty: str = "medium",
        answer_key: str | None = None,
        source_type: str = "ai_generated",
        user_id: str | None = None,
        batch_id: str | None = None,
        primary_kp: str | None = None,
    ) -> str:
        return service.save_custom_question(
            subject,
            question_type,
            stem,
            standard_answer,
            explanation,
            difficulty,
            answer_key,
            source_type,
            user_id,
            batch_id,
            primary_kp,
        )

    @problem_mcp.tool(
        name="grade_choice_question",
        description=(
            "自动批改题库中的选择题，记录作答并联动更新掌握度与错题本。"
            "参数：question_id, user_answer(如 'A'), user_id(可选), session_id(可选), time_spent_sec(可选)"
        ),
    )
    def tool_grade_choice_question(
        question_id: str,
        user_answer: str,
        user_id: str | None = None,
        session_id: str | None = None,
        time_spent_sec: int | None = None,
    ) -> str:
        return service.grade_choice_question(
            question_id, user_answer, user_id, session_id, time_spent_sec
        )

    @problem_mcp.tool(
        name="record_attempt",
        description=(
            "保存主观题/综合题批改结果（is_correct: 0错/1对/2部分对），自动更新掌握度并在错题时加入错题本。"
            "参数：question_id, user_answer, is_correct, score(可选), max_score(可选), "
            "error_reason(concept/calculation/careless/timeout/unfamiliar/other), feedback(评语), "
            "user_id(可选), session_id(可选), batch_id(可选)"
        ),
    )
    def tool_record_attempt(
        question_id: str,
        user_answer: str,
        is_correct: int,
        score: float | None = None,
        max_score: float | None = None,
        error_reason: str | None = None,
        feedback: str | None = None,
        user_id: str | None = None,
        session_id: str | None = None,
        batch_id: str | None = None,
    ) -> str:
        return service.record_attempt(
            question_id,
            user_answer,
            is_correct,
            score,
            max_score,
            error_reason,
            feedback,
            user_id,
            session_id,
            batch_id,
        )

    parsed = urlparse(conf.mcp_urls["problem"])
    port = parsed.port or 8001
    logger.info(f"启动题库与计算 MCP 服务: http://127.0.0.1:{port}/mcp")
    app = create_fastapi_app(problem_mcp)
    uvicorn.run(app, host="0.0.0.0", port=port)


if __name__ == "__main__":
    create_problem_mcp_server()
