"""
edu 考研 408 辅导系统单元测试（零数据库、零网络依赖）。

覆盖：
1. utils.format（日期/Decimal JSON 编码）
2. 408 确定性计算工具（IEEE 754、原反补移码、CIDR 子网划分、Cache 地址划分）
3. SM-2 间隔重复复习算法
4. ConversationMemory 多用户/多会话与考生画像（内存模式）

运行方式：
    python -m unittest tests.test_edu_tools -v
"""

from __future__ import annotations

import json
import os
import sys
import types
import unittest
from datetime import date, datetime, timedelta
from decimal import Decimal

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(PROJECT_ROOT, "src", "agent"))


def _ensure_optional_stubs():
    """在未安装完整运行依赖的精简环境中，桩化外部包以测试纯函数逻辑"""
    for mod in ("mysql", "mysql.connector", "python_a2a", "uvicorn"):
        if mod not in sys.modules:
            try:
                __import__(mod)
            except ImportError:
                stub = types.ModuleType(mod)
                if mod == "python_a2a":
                    stub.FastMCP = object
                    stub.create_fastapi_app = lambda x: x
                sys.modules[mod] = stub
    if hasattr(sys.modules.get("mysql"), "__dict__") and "mysql.connector" in sys.modules:
        sys.modules["mysql"].connector = sys.modules["mysql.connector"]


_ensure_optional_stubs()

from mcp_server.mcp_coach_server import compute_sm2  # noqa: E402
from mcp_server.mcp_problem_server import (  # noqa: E402
    calc_cache_mapping,
    calc_cidr_subnet,
    calc_ieee754,
    calc_radix_and_complement,
)
from memory import ConversationMemory  # noqa: E402
from utils.format import DateEncoder, default_encoder  # noqa: E402


class TestFormatUtils(unittest.TestCase):
    def test_default_encoder_types(self):
        self.assertEqual(default_encoder(date(2026, 12, 20)), "2026-12-20")
        self.assertEqual(
            default_encoder(datetime(2026, 12, 20, 9, 30, 0)), "2026-12-20 09:30:00"
        )
        self.assertEqual(default_encoder(timedelta(hours=1, minutes=5)), "1:05:00")
        self.assertEqual(default_encoder(Decimal("98.5")), 98.5)

    def test_date_encoder_json(self):
        payload = {"d": date(2026, 5, 1), "score": Decimal("12.5")}
        dumped = json.dumps(payload, cls=DateEncoder)
        loaded = json.loads(dumped)
        self.assertEqual(loaded["d"], "2026-05-01")
        self.assertEqual(loaded["score"], 12.5)


class TestDeterministic408Calculators(unittest.TestCase):
    def test_ieee754_float32_roundtrip(self):
        enc = json.loads(calc_ieee754("-12.375", "float32"))
        self.assertEqual(enc["status"], "success")
        self.assertEqual(enc["hex"], "0xC1460000")
        self.assertEqual(enc["sign_bit"], 1)
        self.assertEqual(enc["true_exponent"], 3)
        self.assertEqual(enc["category"], "normal")

        dec = json.loads(calc_ieee754("0xC1460000", "float32"))
        self.assertEqual(dec["status"], "success")
        self.assertAlmostEqual(float(dec["decimal_value"]), -12.375)

    def test_radix_and_complement(self):
        res = json.loads(calc_radix_and_complement(-19, 8))
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["sign_magnitude_原码"], "10010011")
        self.assertEqual(res["ones_complement_反码"], "11101100")
        self.assertEqual(res["twos_complement_补码"], "11101101")
        self.assertEqual(res["twos_complement_hex"], "0xED")
        self.assertEqual(res["excess_code_移码"], "01101101")

        # 8 位补码最小边界 -128
        edge = json.loads(calc_radix_and_complement(-128, 8))
        self.assertEqual(edge["status"], "success")
        self.assertEqual(edge["twos_complement_补码"], "10000000")

        # 溢出报错
        overflow = json.loads(calc_radix_and_complement(128, 8))
        self.assertEqual(overflow["status"], "error")

    def test_cidr_subnet(self):
        res = json.loads(calc_cidr_subnet("192.168.1.0/24", new_prefix=26))
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["network_address"], "192.168.1.0")
        self.assertEqual(res["broadcast_address"], "192.168.1.255")
        self.assertEqual(res["usable_hosts"], 254)
        self.assertEqual(res["subnet_count"], 4)
        self.assertEqual(res["subnets_preview"][0], "192.168.1.0/26")

    def test_cache_mapping(self):
        # 32 位地址，32KB 4 路组相联，块大小 64B => 512 行，128 组 => offset=6, index=7, tag=19
        res = json.loads(calc_cache_mapping(32, 32768, 64, 4))
        self.assertEqual(res["status"], "success")
        self.assertEqual(res["total_lines"], 512)
        self.assertEqual(res["num_sets"], 128)
        self.assertEqual(res["offset_bits"], 6)
        self.assertEqual(res["index_bits"], 7)
        self.assertEqual(res["tag_bits"], 19)


class TestSM2Algorithm(unittest.TestCase):
    def test_sm2_progression_and_reset(self):
        step1 = compute_sm2(quality=4, ease_factor=2.5, interval_days=0, correct_streak=0)
        self.assertEqual(step1["interval_days"], 1)
        self.assertEqual(step1["correct_streak"], 1)

        step2 = compute_sm2(
            quality=5,
            ease_factor=step1["ease_factor"],
            interval_days=step1["interval_days"],
            correct_streak=step1["correct_streak"],
        )
        self.assertEqual(step2["interval_days"], 6)
        self.assertEqual(step2["correct_streak"], 2)

        step3 = compute_sm2(
            quality=5,
            ease_factor=step2["ease_factor"],
            interval_days=step2["interval_days"],
            correct_streak=step2["correct_streak"],
        )
        self.assertGreaterEqual(step3["interval_days"], 14)
        self.assertEqual(step3["mastery_status"], "mastered")

        failed = compute_sm2(
            quality=2,
            ease_factor=step3["ease_factor"],
            interval_days=step3["interval_days"],
            correct_streak=step3["correct_streak"],
        )
        self.assertEqual(failed["interval_days"], 1)
        self.assertEqual(failed["correct_streak"], 0)
        self.assertEqual(failed["mastery_status"], "reviewing")


class TestConversationMemory(unittest.TestCase):
    def test_profile_messages_and_sessions(self):
        mem = ConversationMemory(user_id="stu_1", session_id="s_1", short_term_limit=2)
        mem.update_profile(
            {
                "exam_year": "2027",
                "target_school": "复旦大学",
                "weak_subjects": ["co", "os"],
                "tutor_mode": "socratic",
                "偏好语言": "C",
            }
        )
        self.assertEqual(mem.user_profile["exam_year"], 2027)
        self.assertEqual(mem.user_profile["extra_preferences"]["偏好语言"], "C")
        self.assertIn("复旦大学", mem.get_profile_text())
        self.assertIn("苏格拉底引导", mem.get_profile_text())

        mem.add_message("user", "解释信号量", intent_types=["concept"])
        mem.add_message("assistant", "信号量是用于进程同步的变量")
        mem.add_message("user", "再来一道题")
        self.assertEqual(len(mem.short_term_messages), 2)
        self.assertEqual(mem.session_title, "解释信号量")

        mem.clear(clear_profile=False)
        self.assertEqual(len(mem.short_term_messages), 0)
        self.assertEqual(mem.user_profile["target_school"], "复旦大学")

        new_sid = mem.create_session(title="计组专题", subject="co")
        self.assertTrue(new_sid.startswith("sess-"))
        self.assertEqual(mem.session_subject, "co")


if __name__ == "__main__":
    unittest.main()
