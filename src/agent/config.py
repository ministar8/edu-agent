"""
edu 考研 408 辅导 Agent 项目配置管理模块。
通过 python-dotenv 从项目根目录的 .env 文件读取敏感信息与运行配置。
"""

import os

from dotenv import load_dotenv

# 项目根目录（src/agent/config.py 向上两级）
project_root = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
)

# 加载项目根目录下的 .env（不覆盖已存在的系统环境变量）
load_dotenv(os.path.join(project_root, ".env"))

# 当前运行环境（dev / test / prod / pre_prod）
env = os.getenv("APP_ENV", "dev")


def _get_int_env(key: str, default: int) -> int:
    value = os.getenv(key)
    if value is None or value == "":
        return default
    return int(value)


def _get_float_env(key: str, default: float) -> float:
    value = os.getenv(key)
    if value is None or value == "":
        return default
    return float(value)


class Config:
    def __init__(self):
        # 大模型配置（DashScope / OpenAI 兼容接口）
        self.base_url = os.getenv(
            "LLM_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
        )
        self.api_key = os.getenv("DASHSCOPE_API_KEY")
        self.model_name = os.getenv("LLM_MODEL_NAME", "qwen-plus")
        self.temperature = _get_float_env("LLM_TEMPERATURE", 0.1)

        # MySQL 数据库配置
        self.host = os.getenv("MYSQL_HOST", "localhost")
        self.port = _get_int_env("MYSQL_PORT", 3306)
        self.user = os.getenv("MYSQL_USER", "")
        self.password = os.getenv("MYSQL_PASSWORD", "")
        self.database = os.getenv("MYSQL_DATABASE", "edu")

        # 应用基础配置
        self.timezone = os.getenv("APP_TIMEZONE", "Asia/Shanghai")
        self.default_user_id = os.getenv("DEFAULT_USER_ID", "default_user")
        self.api_host = os.getenv("API_HOST", "127.0.0.1")
        self.api_port = _get_int_env("API_PORT", 8080)

        # 日志配置
        log_path = os.getenv("LOG_FILE", os.path.join("logs", "app.log"))
        self.log_file = os.path.normpath(
            log_path if os.path.isabs(log_path) else os.path.join(project_root, log_path)
        )

        # A2A 子代理地址配置
        self.a2a_urls = {
            "ConceptTutor": os.getenv("CONCEPT_AGENT_URL", "http://127.0.0.1:5005"),
            "ProblemTutor": os.getenv("PROBLEM_AGENT_URL", "http://127.0.0.1:5006"),
            "StudyCoach": os.getenv("COACH_AGENT_URL", "http://127.0.0.1:5007"),
        }

        # MCP 工具服务地址配置
        self.mcp_urls = {
            "problem": os.getenv("PROBLEM_MCP_URL", "http://127.0.0.1:8001"),
            "concept": os.getenv("CONCEPT_MCP_URL", "http://127.0.0.1:8002"),
            "coach": os.getenv("COACH_MCP_URL", "http://127.0.0.1:8003"),
        }

        # 路由：考研 408 意图与对应 A2A 子代理的映射关系
        self.intent = {
            "concept": "ConceptTutor",
            "problem": "ProblemTutor",
            "grading": "ProblemTutor",
            "calc": "ProblemTutor",
            "wrong_book": "StudyCoach",
            "mastery": "StudyCoach",
            "plan": "StudyCoach",
        }

    def get_mysql_config(self) -> dict:
        """返回可直接传入 mysql.connector.connect(**cfg) 的连接参数字典"""
        return {
            "host": self.host,
            "port": self.port,
            "user": self.user,
            "password": self.password,
            "database": self.database,
        }


if __name__ == "__main__":
    cfg = Config()
    print(f"env={env}")
    print(f"log_file={cfg.log_file}")
    print(f"mysql={cfg.user}@{cfg.host}:{cfg.port}/{cfg.database}")
    print(f"api=http://{cfg.api_host}:{cfg.api_port}")
    print(f"a2a_urls={cfg.a2a_urls}")
    print(f"mcp_urls={cfg.mcp_urls}")
