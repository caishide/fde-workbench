#!/usr/bin/env python3
"""独立复算 DIFF-09 签约前试算件三场景金额（零数据库、零服务端导入）。

L3（2026-12-27）使用过一份会话临时脚本，其中整单合计的 7 条断言把同一个
表达式同时当作实际值与期望值（恒真占位）。本脚本是 L5 收尾的替代验算：

- 规则输入只取自 docs/commercialization/rules/five-seat-split-rules.md
  的机器可读 JSON 块；
- 签认侧输入只取自
  docs/ecosystem-v1/m1/DIFF-09-签约前试算件-标准一期试点单-2026-12-03.md
  的三张签认金额表（逐格解析，不手抄期望值）；
- 两侧独立计算后逐格比对，任何一格不一致、单元格不是唯一的两位小数金额、
  或出现重复场景/重复席位行，即以非零退出码失败；
- 另核对规则块的空缺原因码、适用席位、份数，§13 六个场景的自洽性，
  签认的 50/50 里程碑拆分，以及签认件勘误节的席位↔原因码映射句。

用法：python scripts/verify/verify_diff09_signed_trial.py
"""

from __future__ import annotations

import json
import re
import sys
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = ROOT / "docs" / "commercialization" / "rules" / "five-seat-split-rules.md"
SIGNED_PATH = (
    ROOT
    / "docs"
    / "ecosystem-v1"
    / "m1"
    / "DIFF-09-签约前试算件-标准一期试点单-2026-12-03.md"
)
CENT = Decimal("0.01")
SEATS = ("platform", "lead", "delivery", "county", "province")
POOL_SEATS = ("lead", "delivery", "county", "province")
SIGNED_AMOUNT = re.compile(r"¥\s*(\d{1,3}(?:,\d{3})*\.\d{2})")


class Checker:
    def __init__(self) -> None:
        self.total = 0
        self.failures: list[str] = []

    def check(self, label: str, actual: object, expected: object) -> None:
        self.total += 1
        ok = actual == expected
        # 签认件读数在前、规则复算值在后：便于失败时定位是哪一侧不符。
        print(f"{'PASS' if ok else 'FAIL'}  {label}: 签认件={actual}  复算={expected}")
        if not ok:
            self.failures.append(label)


def money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_yuan(text: str) -> Decimal:
    """金额单元格必须恰为一个两位小数金额。"""
    normalized = text.replace("*", "").strip()
    match = re.fullmatch(r"¥\s*([\d,]+\.\d{2})", normalized)
    if not match:
        raise ValueError(f"金额单元格不是唯一的两位小数金额: {text!r}")
    return Decimal(match.group(1).replace(",", ""))


def load_rule_json(rule_text: str) -> dict:
    match = re.search(
        r"<!-- five-seat-split-rules:begin -->\s*```json\s*(.*?)\s*```\s*"
        r"<!-- five-seat-split-rules:end -->",
        rule_text,
        re.S,
    )
    if not match:
        raise ValueError("规则文件中未找到 five-seat-split-rules JSON 块")
    return json.loads(match.group(1))


def load_rule_shape(rules: dict) -> tuple[Decimal, Decimal, dict[str, Decimal]]:
    platform_pct = Decimal(str(rules["platform_share_percent"]))
    pool_pct = Decimal(str(rules["pool_share_percent"]))
    if platform_pct + pool_pct != Decimal("100"):
        raise ValueError("平台份额与池比例之和不是 100")
    shares = {seat: Decimal(str(rules["pool_shares"][seat])) for seat in POOL_SEATS}
    if sum(shares.values(), Decimal("0")) != Decimal(str(rules["pool_total_shares"])):
        raise ValueError("池内份数之和与 pool_total_shares 不一致")
    if set(rules["pool_shares"]) != set(POOL_SEATS) or set(rules["seat_keys"]) != set(SEATS):
        raise ValueError("规则席位集合异常")
    return platform_pct, pool_pct, shares


def compute_seats(rules: dict, base: Decimal, vacant: set[str]) -> dict[str, Decimal]:
    """按规则块独立计算单笔基数的五席金额（平台取残差，舍入与规则一致）。"""
    _, pool_pct, shares = load_rule_shape(rules)
    pool_total = base * pool_pct / Decimal("100")
    amounts = {
        seat: (
            Decimal("0.00")
            if seat in vacant
            else money(pool_total * shares[seat] / Decimal("100"))
        )
        for seat in POOL_SEATS
    }
    amounts["platform"] = money(base - sum(amounts.values(), Decimal("0")))
    if sum(amounts.values(), Decimal("0")) != base:
        raise ValueError(f"复算五席合计 {sum(amounts.values())} ≠ 基数 {base}")
    return {seat: amounts[seat] for seat in SEATS}


def classify_row(label: str) -> str:
    if label == "合计":
        return "total"
    if label.startswith("平台"):
        return "platform"
    if "拉单" in label and "交付" in label:
        return "combined"
    if label.startswith("拉单"):
        return "lead"
    if label.startswith("交付"):
        return "delivery"
    if "区县" in label and "省级" in label:
        return "both_zero"
    if label.startswith("区县"):
        return "county"
    if label.startswith("省级"):
        return "province"
    raise ValueError(f"无法识别的签认表行: {label!r}")


def scenario_tables(text: str) -> dict[str, dict[str, tuple[Decimal, Decimal, Decimal]]]:
    blocks: dict[str, dict[str, tuple[Decimal, Decimal, Decimal]]] = {}
    for part in re.split(r"(?m)^### ", text)[1:]:
        match = re.match(r"(场景 [ABC])", part.splitlines()[0].strip())
        if not match:
            continue
        scenario = match.group(1)
        if scenario in blocks:
            raise ValueError(f"签认件重复场景标题: {scenario}")
        rows: dict[str, tuple[Decimal, Decimal, Decimal]] = {}
        for line in part.splitlines():
            if not line.strip().startswith("|"):
                continue
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            if not cells or cells[0] == "席位" or set(cells[0]) <= set("-: ") or len(cells) < 5:
                continue
            row_key = classify_row(cells[0].replace("*", "").strip())
            if row_key in rows:
                raise ValueError(f"{scenario} 签认件重复席位行: {row_key}")
            rows[row_key] = (parse_yuan(cells[2]), parse_yuan(cells[3]), parse_yuan(cells[4]))
        blocks[scenario] = rows
    missing = {"场景 A", "场景 B", "场景 C"} - set(blocks)
    if missing:
        raise ValueError(f"签认件缺少场景表: {sorted(missing)}")
    return blocks


def row_expected(
    key: str,
    g4: dict[str, Decimal],
    g8: dict[str, Decimal],
    g4_total: Decimal,
    g8_total: Decimal,
) -> tuple[Decimal, Decimal, Decimal]:
    if key == "total":
        return (g4_total, g8_total, g4_total + g8_total)
    if key == "combined":
        return (
            g4["lead"] + g4["delivery"],
            g8["lead"] + g8["delivery"],
            g4["lead"] + g4["delivery"] + g8["lead"] + g8["delivery"],
        )
    if key == "both_zero":
        return (Decimal("0.00"), Decimal("0.00"), Decimal("0.00"))
    return (g4[key], g8[key], g4[key] + g8[key])


def _erratum_mapping_is_valid(text: str) -> bool:
    match = re.search(r"(?m)^## 四、勘误.*$", text, re.S)
    if not match:
        return False
    body = match.group(0)
    return all(
        sentence in body
        for sentence in (
            "区县席原记 `no_district_partner` 应读作 `self_sourced_self_delivered`。",
            "只有项目确无市县服务商时才使用 `no_county_partner`。",
            "省级席仍记 `no_province_partner`。",
        )
    )


def _milestone_split_is_approved(text: str) -> bool:
    return all(
        token in text
        for token in (
            "G4 启动节点（首款）：¥27,500.00",
            "G8 验收节点（尾款）：¥27,500.00",
            "里程碑拆分（示例 50% / 50%）",
        )
    )


def main() -> int:
    checker = Checker()
    rule_text = RULES_PATH.read_text(encoding="utf-8")
    signed_text = SIGNED_PATH.read_text(encoding="utf-8")
    rules = load_rule_json(rule_text)
    platform_pct, pool_pct, shares = load_rule_shape(rules)
    checker.check("规则平台份额%", platform_pct, Decimal("30"))
    checker.check("规则池比例%", pool_pct, Decimal("70"))
    checker.check(
        "规则池内份数",
        shares,
        {"lead": Decimal("30"), "delivery": Decimal("50"), "county": Decimal("10"), "province": Decimal("10")},
    )

    base_match = re.search(r"合同总额（计提基数）\*\*：¥([\d,]+\.\d{2})", signed_text)
    g4_match = re.search(r"G4 启动节点（首款）：¥([\d,]+\.\d{2})", signed_text)
    g8_match = re.search(r"G8 验收节点（尾款）：¥([\d,]+\.\d{2})", signed_text)
    if not (base_match and g4_match and g8_match):
        raise ValueError("签认件缺少合同总额或里程碑金额")
    base = Decimal(base_match.group(1).replace(",", ""))
    g4_total = Decimal(g4_match.group(1).replace(",", ""))
    g8_total = Decimal(g8_match.group(1).replace(",", ""))
    checker.check("签认件计提基数", base, Decimal("55000.00"))
    checker.check("签认件里程碑合计=计提基数", g4_total + g8_total, base)
    checker.check("签认件 50/50 里程碑", _milestone_split_is_approved(signed_text), True)

    tables = scenario_tables(signed_text)
    scenario_config = {
        "场景 A": set(),
        "场景 B": {"county", "province"},
        "场景 C": {"province"},
    }
    for scenario, vacant in scenario_config.items():
        g4 = compute_seats(rules, g4_total, vacant)
        g8 = compute_seats(rules, g8_total, vacant)
        rows = tables[scenario]
        expected_rows = {
            "场景 A": {"platform", "lead", "delivery", "county", "province", "total"},
            "场景 B": {"platform", "combined", "both_zero", "total"},
            "场景 C": {"platform", "lead", "delivery", "county", "province", "total"},
        }[scenario]
        if set(rows) != expected_rows:
            raise ValueError(
                f"{scenario} 签认表行集合异常: 实际={sorted(rows)} 期望={sorted(expected_rows)}"
            )
        for key, actual in rows.items():
            expected = row_expected(key, g4, g8, g4_total, g8_total)
            for column, actual_value, expected_value in zip(
                ("G4", "G8", "整单"), actual, expected, strict=True
            ):
                checker.check(f"{scenario}·{key}·{column}", actual_value, expected_value)

    codes = set(rules["vacant_reason_codes"])
    checker.check(
        "空缺原因码闭集",
        codes,
        {
            "no_province_partner",
            "no_county_partner",
            "self_sourced_self_delivered",
            "no_sourcer",
        },
    )
    by_code = {item["code"]: item for item in rules["vacancy_rules"]}
    checker.check("省级空缺码适用 province", by_code["no_province_partner"].get("seat"), "province")
    checker.check("省级空缺码份数", Decimal(str(by_code["no_province_partner"]["shares"])), shares["province"])
    checker.check("市县空缺码适用 county", by_code["no_county_partner"].get("seat"), "county")
    checker.check("市县空缺码份数", Decimal(str(by_code["no_county_partner"]["shares"])), shares["county"])
    checker.check(
        "自拉自交适用席位",
        set(by_code["self_sourced_self_delivered"].get("seats", [])),
        {"county", "province"},
    )
    checker.check("自拉自交份数", Decimal(str(by_code["self_sourced_self_delivered"]["shares_each"])), shares["county"])
    checker.check("无拉单方码适用 lead", by_code["no_sourcer"].get("seat"), "lead")
    checker.check("无拉单方码份数", Decimal(str(by_code["no_sourcer"]["shares"])), shares["lead"])

    scenario_base = Decimal(str(rules["scenarios_base_amount"]))
    json_scenarios = {item["name"]: item for item in rules["scenarios"]}
    for name, vacant in {
        "full": set(),
        "no_province_partner": {"province"},
        "county_self_sourced_self_delivered": {"county"},
        "province_self_sourced_self_delivered": {"province"},
        "both_vacant": {"county", "province"},
        "no_sourcer": {"lead"},
    }.items():
        declared = {seat: Decimal(str(json_scenarios[name][seat])) for seat in SEATS}
        checker.check(f"规则§13场景·{name}", compute_seats(rules, scenario_base, vacant), declared)

    checker.check("签认件勘误映射", _erratum_mapping_is_valid(signed_text), True)

    print()
    if checker.failures:
        print(f"RESULT: {len(checker.failures)} FAIL / {checker.total} checks")
        for label in checker.failures:
            print(f"  - {label}")
        return 1
    print(f"RESULT: ALL PASS ({checker.total} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
