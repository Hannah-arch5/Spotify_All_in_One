#!/usr/bin/env python3
"""Ask Gemini to repair only a report's integrated sections."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from assemble_gemini_report_from_briefs import (
    _compact_brief,
    _extract_targeted_section,
    _generate_text,
    _read_json,
    _split_synthesis,
    _synthesis_issues,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package-dir", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--issue", action="append", required=True)
    parser.add_argument("--model", default="gemini-2.5-flash")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--repair-fifth", action="store_true")
    parser.add_argument("--rebuild-fifth-from-briefs", action="store_true")
    parser.add_argument("--compact-fifth", action="store_true")
    parser.add_argument("--reuse-fifth-file", action="store_true", help="Validate a saved fifth-section response without another Gemini call.")
    parser.add_argument("--apply-fifth", action="store_true", help="Apply the validated fifth section without changing other report content.")
    parser.add_argument("--repair-first", action="store_true")
    parser.add_argument("--repair-fourth", action="store_true")
    parser.add_argument("--support-index", action="append", type=int, help="Episode brief to cite for a targeted fourth-section repair.")
    args = parser.parse_args()
    if args.apply_fifth and not (args.repair_fifth or args.compact_fifth):
        parser.error("--apply-fifth requires --repair-fifth or --compact-fifth")
    if args.reuse_fifth_file and not (args.repair_fifth or args.compact_fifth):
        parser.error("--reuse-fifth-file requires --repair-fifth or --compact-fifth")
    if args.repair_fourth and not args.support_index:
        parser.error("--repair-fourth requires at least one --support-index")
    if args.rebuild_fifth_from_briefs and not args.repair_fifth:
        parser.error("--rebuild-fifth-from-briefs requires --repair-fifth")

    evidence = _read_json(args.package_dir / "transcript-evidence-full.json")
    run_id = str(evidence["run_id"])
    chunk_dir = ROOT / "data" / "gemini_chunks" / run_id
    report = args.report.read_text(encoding="utf-8")
    second = re.search(r"^## 第二部分.*?(?=^## 第三部分)", report, re.DOTALL | re.MULTILINE)
    if not second:
        raise SystemExit("Report is missing its locked episode section.")
    if args.repair_first:
        first = re.search(r"^## 第一部分.*?(?=^## 第二部分)", report, re.DOTALL | re.MULTILINE)
        if not first:
            raise SystemExit("Report is missing its first section.")
        prompt = "\n".join([
            "你是本期 Gemini 研报主编。只输出 `## 第一部分：摘要 (Summary)` 及其修订正文，不输出主标题或其他章节。",
            "保留原稿的跨节目重点和约700-900汉字深度，不增加新事实。",
            "凡涉及 NSA、CIA、密码学漏洞、研究限制等，必须明确写成节目援引报道或主持人判断，指出尚未独立核验；不得写成已证实或已实施政策。",
            "若该争议材料无法稳妥归因，就删去它，改用已核验的其他共同机制支撑该段。不要把它作为全篇核心结论。",
            "本次问题：", *[f"- {issue}" for issue in args.issue],
            "原第一部分：\n" + first.group(0),
        ])
        response = _generate_text(prompt, model=args.model, max_output_tokens=3000, temperature=0.1, timeout=args.timeout)
        saved = ROOT / "data" / "gemini_chunks" / str(_read_json(args.package_dir / "transcript-evidence-full.json")["run_id"]) / "synthesis-first-editorial-review.md"
        saved.write_text(response, encoding="utf-8")
        match = re.search(r"^## 第一部分.*\Z", response, re.DOTALL | re.MULTILINE)
        if not match or not 650 <= len(match.group(0)) <= 1200:
            raise SystemExit(f"Gemini first section failed structure/length gate; saved {saved}")
        revised = report[:first.start()] + match.group(0).strip() + "\n\n" + report[second.start():]
        args.report.write_text(revised, encoding="utf-8")
        print(args.report)
        return
    if args.repair_fourth:
        fourth = re.search(r"^## 第四部分.*?(?=^## 第五部分)", report, re.DOTALL | re.MULTILINE)
        if not fourth:
            raise SystemExit("Report is missing its fourth section.")
        supporting = "\n\n".join(
            _compact_brief((chunk_dir / f"{index:02d}-episode-brief.md").read_text(encoding="utf-8"))
            for index in args.support_index
        )
        prompt = "\n".join([
            "你是本期 Gemini 主编。仅修订并输出第四部分，保留三个跨集机制和原有分析深度；内部小标题只能是独立的加粗行，不得用 ###。",
            "争议性监管动机、游说效果与政治后果必须明确归因于节目/嘉宾观点或报告推论，并写明尚未独立核验；不得将推测写成已经发生的政策事实。",
            "不要改动其他部分，不添加证据外的新事实，正文关键判断适度加粗。",
            "问题：", *[f"- {issue}" for issue in args.issue],
            "原第四部分：\n" + fourth.group(0),
            "相关逐集摘要：\n" + supporting,
        ])
        response = _generate_text(prompt, model=args.model, max_output_tokens=4096, temperature=0.1, timeout=args.timeout)
        saved = chunk_dir / "synthesis-fourth-editorial-review.md"
        saved.write_text(response, encoding="utf-8")
        match = re.search(r"^## 第四部分.*\Z", response, re.DOTALL | re.MULTILINE)
        if not match or "### " in match.group(0) or len(re.findall(r"(?m)^\*\*[^*\n]+\*\*$", match.group(0))) < 3:
            raise SystemExit(f"Gemini fourth section failed structure gate; saved {saved}")
        args.report.write_text(report[:fourth.start()] + match.group(0).strip() + "\n\n" + report[fourth.end():], encoding="utf-8")
        print(args.report)
        return
    integrated = report[:second.start()] + report[second.end():]
    briefs = []
    for episode in evidence["episodes"]:
        index = int(episode["index"])
        brief = (chunk_dir / f"{index:02d}-episode-brief.md").read_text(encoding="utf-8")
        briefs.append(_compact_brief(brief))

    prompt = "\n".join([
        "你是本期 Spotify 播客情报研报的 Gemini 主编。只修订下面已有的综合稿，保持第二部分逐集内容完全不变。",
        "只输出一个双语 Markdown # 主标题，以及第一、第三、第四、第五部分，绝不输出第二部分、解释或自检文字。",
        "主标题是一句自然、完整、有建设性的总结判断，英文在括号中对应翻译；不要夸大为全球共识，不要指引式的‘应/必须’。",
        "第三、四、五部分保留至少三个跨节目综合主题和既有深度；内部小标题只能用单独一行 **加粗**，不得用 ### 或斜体。",
        "所有争议性政治、情报、犯罪、密码学和公司财务主张必须明确写成节目或嘉宾转述且未获独立核验；不得把报道中的请求、考虑或预测升级为已实施政策或确定事实。",
        "第五部分的行动只给负责人、顺序、资源约束、退出条件及可观察的验证指标；绝不编造固定季度、月份、预算、成本或绩效阈值。",
        "不添加逐集摘要中没有的事实，不硬把非 AI 集数并入 AI 机制，不用夸张、绝对化措辞。保留能被来源支持的具体案例、机制和反证。",
        "本次必须修复的问题：",
        *[f"- {issue}" for issue in args.issue],
        "\n现有综合稿：\n" + integrated,
        "\n逐集精简摘要（仅用于核对事实与归因，不需重写第二部分）：\n" + "\n\n---\n\n".join(briefs),
    ])
    output = chunk_dir / "synthesis-editorial-review.md"
    if args.repair_fifth or args.compact_fifth:
        candidate = integrated
        parts = list(_split_synthesis(candidate))
        if args.compact_fifth:
            fifth_prompt = "\n".join([
                "你是本期研报的 Gemini 主编。只压缩下方已由 Gemini 生成的第五部分，不增加任何新事实。只输出第五部分标题与正文。",
                "保留三个独立加粗主题，每主题严格两段：第一段为跨集证据、机制与边界；第二段须逐字包含“资源约束”“退出条件”“验证指标”，并写明负责人、顺序与各自具体内容。",
                "总长度（含小标题）控制在1200-1600个汉字，删掉重复形容词、宏大断言和不必要的例子，保持自然连贯，不用列表。",
                "不得添加固定月数、季度、百分比或未经独立核验的政策事实；正文关键判断适度加粗。",
                "本次必须修复的问题：" + "；".join(args.issue),
                "现有第五部分：\n" + parts[4],
                "上一版过短且缺少退出条件，仅可参考其中已删除固定阈值的表述：\n"
                + (chunk_dir / "synthesis-fifth-editorial-review.md").read_text(encoding="utf-8")
                if (chunk_dir / "synthesis-fifth-editorial-review.md").exists() else "",
            ])
        else:
            fifth_briefs = briefs
            fifth_prompt = "\n".join([
            "你是 Spotify 播客研报的 Gemini 主编。只输出 `## 第五部分：结论与战略意义 (Conclusion and Strategic Implications)` 及正文，不输出其他部分。",
            "把现有第五部分压实成恰好三个综合主题，每个主题用独立一行 `**主题一/二/三：自然小标题**`，每主题严格两个完整自然段，总计1200-1450个汉字。",
            "每个主题第一段说明两集以上的具体证据、跨集机制和适用边界；第二段必须明确负责人、行动先后顺序、资源约束、退出条件、至少一个可观察的验证指标。写成连贯正文，禁止项目符号清单。",
            "正文中的关键判断适度加粗，不能只加粗小标题。每主题不超过约550汉字，避免为了字数重复旧论述。",
            "绝不编造固定月份、季度、预算、成本或绩效阈值；不得把节目援引的 NSA/CIA 密码学叙述写成已实施政策或作为企业行动前提。",
            "公司自述和节目转述必须明确归因，争议内容注明未独立核验；不要添加精简摘要之外的事实。",
            "不要声称传统审查已彻底饱和、闭源厂商有无限定价权、开源迁移不可避免，或将节目观点推广为全社会因果定律；不使用百万级样本、连续数月、心理危机发生率等没有基数的指标。",
            "从本期节目中选择最有来源支撑的三个跨集主题，沿用现有第五部分的核心机制；不要套用其他期的预设主题。",
            ("\n现有第五部分已被质量检查拒收，不要参考或复用其措辞、数字或主题结构。\n"
             if args.rebuild_fifth_from_briefs else
             "\n现有第五部分（只保留有来源的机制，不复制冗长措辞）：\n" + parts[4]),
            "\n可用逐集精简摘要：\n" + "\n\n---\n\n".join(fifth_briefs),
            ])
        fifth_path = chunk_dir / "synthesis-fifth-editorial-review.md"
        fifth = (fifth_path.read_text(encoding="utf-8") if args.reuse_fifth_file else
                 _generate_text(fifth_prompt, model=args.model, max_output_tokens=4096,
                                temperature=0.1, timeout=args.timeout))
        if not args.reuse_fifth_file:
            fifth_path.write_text(fifth, encoding="utf-8")
        _, parts[4] = _extract_targeted_section(fifth, "fifth")
        parts[4] = re.sub(r"(?m)^([^\n*#][^\n]*)\n(?=[^\n*#])", r"\1\n\n", parts[4])
        forbidden = [r"(?:连续|超过|至少|不低于|高于|低于).{0,8}(?:季度|个月|百分之|%)", r"NSA|CIA|密码学合规政策"]
        if any(re.search(pattern, parts[4], re.IGNORECASE) for pattern in forbidden):
            raise SystemExit("Gemini fifth section retained a fixed threshold or unsupported policy premise.")
        themes = re.split(r"(?m)^\*\*主题[一二三][：:][^*\n]+\*\*\s*$", parts[4])[1:]
        if len(themes) != 3 or any(len([p for p in theme.strip().split("\n\n") if p.strip()]) != 2 for theme in themes):
            raise SystemExit("Gemini fifth section does not have two complete paragraphs per theme.")
        if any(not all(word in theme.split("\n\n", 1)[1] for word in ("退出", "指标"))
               or not any(word in theme for word in ("资源", "成本", "受限")) for theme in themes):
            raise SystemExit("Gemini fifth section is missing actionable constraints or checks.")
        candidate = "\n\n".join(parts) + "\n"
        output.write_text(candidate, encoding="utf-8")
    else:
        candidate = _generate_text(
            prompt, model=args.model, max_output_tokens=12288,
            temperature=0.1, timeout=args.timeout,
        )
        output.write_text(candidate, encoding="utf-8")
    issues = _synthesis_issues(_split_synthesis(candidate))
    if issues:
        raise SystemExit(f"Candidate saved at {output}; quality issues: {'; '.join(issues)}")
    if args.apply_fifth:
        fifth_match = re.search(r"^## 第五部分.*\Z", report, re.DOTALL | re.MULTILINE)
        if not fifth_match:
            raise SystemExit("Report is missing its fifth section.")
        args.report.write_text(report[:fifth_match.start()] + parts[4].strip() + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
