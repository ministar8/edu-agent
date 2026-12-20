"""
edu A2A 子代理端到端连通性测试（需先启动对应的 MCP 与 A2A 服务）。

运行方式：
    RUN_E2E_A2A=1 python -m unittest tests.test_a2a_agents -v
"""

from __future__ import annotations

import os
import sys
import unittest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "src", "agent"))

from config import Config  # noqa: E402

RUN_E2E = os.getenv("RUN_E2E_A2A") == "1"


@unittest.skipUnless(RUN_E2E, "跳过端到端测试（设置 RUN_E2E_A2A=1 且启动服务后运行）")
class TestEduA2AAgents(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from python_a2a import A2AClient

        cls.conf = Config()
        cls.A2AClient = A2AClient

    def test_concept_tutor(self):
        client = self.A2AClient(self.conf.a2a_urls["ConceptTutor"])
        res = client.ask("简述操作系统中进程与线程的核心区别")
        self.assertTrue(res)

    def test_problem_tutor_calc(self):
        client = self.A2AClient(self.conf.a2a_urls["ProblemTutor"])
        res = client.ask("把 -12.375 转成 IEEE 754 单精度十六进制")
        self.assertIn("C1460000", str(res).upper())

    def test_study_coach(self):
        client = self.A2AClient(self.conf.a2a_urls["StudyCoach"])
        res = client.ask("帮我查看今天需要复习的错题")
        self.assertTrue(res)


if __name__ == "__main__":
    unittest.main()
