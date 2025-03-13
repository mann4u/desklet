"""测试夹具：合成邮件与合成对话输入（不含任何真实内容）。"""

from __future__ import annotations

SYNTHETIC_EMAIL_A = """\
主题：项目进度同步
正文：本季度三个里程碑已完成两个，第三个因接口联调延后三天。
请协助总结要点与下一步建议。
"""

SYNTHETIC_DRAFT_B = "请把下面这句话翻译成英文：会议改到明天下午三点。"


def make_synthetic_email(subject: str = "进度同步", lines: int = 3) -> str:
    body = "\n".join(f"第 {index} 点：合成内容 {index}。" for index in range(1, lines + 1))
    return f"主题：{subject}\n正文：\n{body}\n"
