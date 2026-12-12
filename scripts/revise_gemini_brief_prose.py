#!/usr/bin/env python3
"""Revise only a Gemini brief's summary and value prose."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from generate_chunked_gemini_report import _generate_text, _replace_section, _section, _standalone_field


def paragraphs(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--brief", type=Path, required=True)
    parser.add_argument("--issue", action="append", required=True)
    parser.add_argument("--model", default="gemini-2.5-flash")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--use-saved", action="store_true")
    args = parser.parse_args()

    brief = args.brief.read_text(encoding="utf-8")
    summary = _section(brief, "核心内容摘要", "情报价值点")
    value = _section(brief, "情报价值点", "关键金句 / 结论")
    evidence = brief.split("- 证据锚点：", 1)[-1]
    prompt = "\n".join([
        "你是 Gemini 播客研报编辑。只修改以下同一集的核心内容摘要和情报价值点，不改变引句、证据、标题、链接或其他字段。",
        "只输出 `- 核心内容摘要：` 与 `- 情报价值点：` 两个字段；摘要写3-4个自然段，目标850-1050非空白字，价值点写2-3段，目标350-500字。",
        "每一处涉及密码学漏洞、NSA/CIA、政府行政请求或公司行动的叙述都必须明确归因于节目援引的报道或主持人判断，并写明尚未经独立核验。",
        "严格区分媒体报道的请求/考虑、数学或密码学理论风险、已经实施的政策与经证实的安全漏洞。没有来源的实施结论一律不得写出。",
        "不要把节目报道直接变成企业必须调整研发架构的指令；价值点只能提出待核验风险、观察指标与适用边界。不要添加新事实。",
        "本次具体问题：", *[f"- {issue}" for issue in args.issue],
        "\n原摘要：\n" + summary,
        "\n原价值点：\n" + value,
        "\n现有证据原句（只用于归因与范围核对）：\n" + evidence[:6500],
    ])
    response_path = args.brief.with_name(args.brief.stem + ".prose-revision.md")
    if args.use_saved:
        response = response_path.read_text(encoding="utf-8")
    else:
        response = _generate_text(prompt, model=args.model, max_output_tokens=4096, temperature=0.1, timeout=args.timeout)
        response_path.write_text(response, encoding="utf-8")
    new_summary = _standalone_field(response, "核心内容摘要")
    new_value = _standalone_field(response, "情报价值点")
    new_summary = re.sub(r"(?<![。！？.!?])\n\s*\n(?=[^\n])", "", new_summary)
    checks = [
        ("核心内容摘要", new_summary, 800, 1150, 3, 4),
        ("情报价值点", new_value, 320, 550, 2, 3),
    ]
    for label, content, lower, upper, min_paras, max_paras in checks:
        length = len(re.sub(r"\s+", "", content))
        count = len(paragraphs(content))
        if not lower <= length <= upper or not min_paras <= count <= max_paras:
            raise SystemExit(f"{label} failed length/paragraph gate: {length} chars, {count} paragraphs; saved {response_path}")
    if not re.search(r"(?:未经|尚未(?:经过)?).{0,3}独立核验", new_summary):
        raise SystemExit(f"Summary lacks explicit verification boundary; saved {response_path}")
    updated = _replace_section(brief, "核心内容摘要", "情报价值点", new_summary)
    updated = _replace_section(updated, "情报价值点", "关键金句 / 结论", new_value)
    args.brief.write_text(updated, encoding="utf-8")
    print(args.brief)


if __name__ == "__main__":
    main()
