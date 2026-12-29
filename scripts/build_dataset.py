#!/usr/bin/env python3
"""CLI builder and verifier for the L1 node golden/train/val and public datasets (Python 3.9+ stdlib)."""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Mapping, Sequence

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"
if str(_SRC_DIR) not in sys.path:
    sys.path.insert(0, str(_SRC_DIR))

from kevh import registry, secrets  # noqa: E402
from kevh.dataset.extractors import wf_01, wf_03, wf_08, wf_12, wf_15  # noqa: E402
from kevh.dataset.leakage import check_all_leakage  # noqa: E402
from kevh.dataset.pipeline import build_dataset, check_dataset  # noqa: E402
from kevh.dataset.schema import SourceDoc, sha256_file, validate_sample  # noqa: E402
from kevh.dataset.sources import load_source_docs  # noqa: E402

PUBLIC_WF_MODULES = (wf_01, wf_03, wf_08, wf_12, wf_15)
PUBLIC_WF_IDS: tuple[str, ...] = tuple(m.NODE_ID for m in PUBLIC_WF_MODULES)
SOURCE_PIN_FILENAME = "source_pin.json"
EXPECTED_PUBLIC_WORKFLOW_ALIAS = "workflow"
_COMMIT_HEX40_RE = re.compile(r"^[0-9a-f]{40}$")
_SHA256_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_PIN_SOURCE_REF_RE = re.compile(r"^@([A-Za-z0-9_-]+)/([A-Za-z0-9_./\u4e00-\u9fff-]+)$")
_UNIX_ABS_PATH_RE = re.compile(r"(/(?:Users|home|private|var|tmp|opt|Volumes)/[^\s'\":;,)}\]]+)")
_WIN_ABS_PATH_RE = re.compile(r"([A-Za-z]:\\(?:Users|Temp|Windows)\\[^\s'\":;,)}\]]+)")
_UNSET = object()
_DRIFT_SPLIT_SPECS: tuple[tuple[str, str, str], ...] = (
    ("all", "all.jsonl", "golden"),
    ("train", "train.jsonl", "train"),
    ("val", "val.jsonl", "val"),
)

# Split-disjoint components, artifacts, and sentence styles so synthetic units stay well below
# the 0.72 / 0.80 Jaccard similarity gates both intra-split and cross-split.
_SYNTH_COMPONENTS: dict[str, tuple[str, ...]] = {
    "golden": (
        "CLI 旗標解析器",
        "里程碑切片管線",
        "快照快取索引",
        "工作樹隔離管理器",
        "契約檢查守護程序",
        "規則路由分派器",
        "摘要雜湊驗證器",
        "設定合併載入器",
        "增量重建協調器",
        "語意引文掃描器",
        "階段輸出格式化器",
        "分支追蹤稽核器",
        "權重門檻計分器",
        "跨平台路徑轉譯層",
        "唯讀來源鎖定器",
    ),
    "train": (
        "非同步排程佇列",
        "角色權限矩陣",
        "標記一致性檢查器",
        "結構化日誌匯出器",
        "靜態編譯前處理器",
        "環境相容探針",
        "暫存目錄清理器",
        "參數驗證中介層",
        "批次送審打包器",
        "語言包載入管線",
        "狀態機轉移守護",
        "檔案指紋比對器",
    ),
    "val": (
        "全文索引重建器",
        "稽核報告彙整器",
        "路徑正規化輔助函式",
        "部署前置檢核腳本",
        "組態覆寫解析器",
        "執行期狀態遷移器",
        "相依圖譜驗證器",
        "測試夾具產生器",
    ),
}

_SYNTH_VERBS: dict[str, tuple[str, ...]] = {
    "golden": ("重構並強化", "拆解並驗證", "新增自動化保護於", "補齊契約與邊界測試於", "調整並行流程於"),
    "train": ("實作雙向檢查於", "設計增量更新於", "封裝防呆邏輯於", "導入結構校驗於", "擴充相容處理於"),
    "val": ("稽核並確認", "壓測並收斂", "校正執行路徑於", "建立回歸基準於", "核對邊界條件於"),
}

_SYNTH_DETAILS: dict[str, tuple[str, ...]] = {
    "golden": (
        "避免在多工作階段交接時發生競態寫入或殘留暫存檔",
        "確保異常輸入皆能在前置階段立即失敗並留下明確診斷",
        "使離線執行與容器化測試環境維持一致的確定性行為",
        "防止未受控的狀態擴散影響相鄰模組的契約穩定性",
        "保證所有輸出欄位與預先約定的結構完全吻合且無遺漏",
    ),
    "train": (
        "當偵測到邊界條件偏移時立即切換至保守驗證模式",
        "讓不同作業系統與檔案系統權限模型下皆能安全收斂",
        "透過明確的錯誤碼與摘要紀錄縮短問題定位時間",
        "維持高可讀性的步驟追蹤與可重複驗證的執行結果",
        "避免靜默略過關鍵步驟導致下游評估失真或漏檢",
    ),
    "val": (
        "在正式合併前完成跨階段覆蓋率與零洩漏指標檢核",
        "驗證極端邊界個案仍能精準觸發預期的保護機制",
        "確保所有產物雜湊值與清單紀錄保持嚴格一致",
        "提供可獨立重現的驗證跡證供後續審計追蹤",
        "確認無外部私密依賴時仍可穩定完成完整檢查流程",
    ),
}


def _render_jsonl(samples: Sequence[Mapping[str, Any]]) -> str:
    lines = [json.dumps(sample, ensure_ascii=False, sort_keys=True) for sample in samples]
    return "\n".join(lines) + ("\n" if lines else "")


def _parse_jsonl(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8")
    rows: list[dict[str, Any]] = []
    for line_no, line in enumerate(raw.splitlines(), start=1):
        stripped = line.strip()
        if not stripped:
            continue
        obj = json.loads(stripped)
        if not isinstance(obj, dict):
            raise ValueError(f"{path.name}:{line_no} is not a JSON object.")
        rows.append(obj)
    return rows


def _load_public_wf_nodes(base_root: Path) -> dict[str, dict[str, Any]]:
    nodes_path = base_root / "config" / "nodes.json"
    raw_nodes = registry.load_nodes(path=nodes_path)
    wf_nodes = {
        str(node["id"]): dict(node)
        for node in registry.l1_nodes(raw_nodes)
        if str(node.get("id", "")) in PUBLIC_WF_IDS
    }
    missing = [nid for nid in PUBLIC_WF_IDS if nid not in wf_nodes]
    if missing:
        raise ValueError(f"Missing public WF L1 node(s) in config/nodes.json: {', '.join(missing)}")
    return wf_nodes


_SYNTH_ARTIFACTS: dict[str, tuple[str, ...]] = {
    "golden": (
        "scripts/slice_runner.sh",
        "src/core/dispatcher.py",
        "config/routing_rules.yaml",
        "docs/guides/handoff_sop.md",
        "tests/unit/test_guardrails.py",
        "src/cache/snapshot_index.py",
        "lib/path_normalizer.sh",
        "templates/audit_summary.md",
        "src/sync/fence_coordinator.py",
        "docs/specs/workflow_contract.md",
        "tools/schema_checker.py",
        "src/cli/arg_parser.py",
    ),
    "train": (
        "workers/queue_scheduler.py",
        "src/auth/role_matrix.py",
        "scripts/validate_tags.sh",
        "src/logging/event_exporter.py",
        "tools/static_precheck.py",
        "lib/env_probe.sh",
        "scripts/cleanup_tmp.sh",
        "src/middleware/param_guard.py",
        "tools/batch_packager.py",
        "locales/zh_TW/messages.json",
        "src/fsm/state_guard.py",
        "src/hash/fingerprint_diff.py",
    ),
    "val": (
        "src/search/index_rebuilder.py",
        "reports/audit_digest.md",
        "lib/win_posix_compat.sh",
        "scripts/preflight_deploy.sh",
        "src/config/override_loader.py",
        "src/runtime/state_migrator.py",
        "tools/dep_graph_lint.py",
        "tests/fixtures/sample_bundle.json",
    ),
}

_SYNTH_CONTEXTS: dict[str, tuple[str, ...]] = {
    "golden": (
        "針對多代理並行開發流程進行調校",
        "因應跨平台終端機執行差異而調整",
        "為了確保自動化驗收閘門零誤差",
        "在離線測試環境重現邊界異常後修正",
        "配合階段交接摘要格式的標準化需求",
        "依循唯讀來源不可變原則進行改善",
        "於高併發排程模擬後補強防護邏輯",
        "考量長期維護成本與可讀性而整理",
        "解決冷啟動初始化順序不穩定的問題",
        "強化前置特徵抽取的精準度與穩定性",
    ),
    "train": (
        "根據近期回歸測試回饋進行微調",
        "為支援大型工作區批次執行而擴充",
        "在隔離沙盒驗證通過後補齊對應規則",
        "降低非預期邊界輸入造成的誤判率",
        "統一不同執行階段之間的交接資料格式",
        "改善錯誤訊息的可追蹤性與定位效率",
        "針對 Windows 與 macOS 路徑差異做相容",
        "確保設定覆寫層級遵循單一真相來源",
    ),
    "val": (
        "於發佈前驗證階段執行端到端查核",
        "模擬完全無外部相依套件的乾淨環境",
        "針對低頻邊界案例進行獨立抽樣覆核",
        "確認所有產物與雜湊清單完全對齊",
        "驗證異常降級路徑仍維持預期安全性",
        "在嚴格離線模式檢驗輸出結構完整性",
    ),
}


def _build_synthetic_docs_for_node(node_id: str) -> list[SourceDoc]:
    """Build deterministic, split-disjoint synthetic SourceDocs matching a WF node's rule taxonomy."""
    counts = {"golden": 64, "train": 36, "val": 24}
    docs: list[SourceDoc] = []

    wf01_complex_pairs = (
        ("跨模組", "契約"),
        ("平行", "worktree"),
        ("orchestrator", "self-succession"),
        ("審計", "auditor"),
        ("planner", "swarm"),
        ("高風險", "紅線"),
        ("權限", "金流"),
        ("批次刪", "寫入鎖"),
        ("write fence", "payment lock"),
        ("critical write path", "phase 1"),
        ("接班", "milestones"),
        ("跨模組", "worktree"),
    )
    wf01_complex_single = (
        "契約", "審計", "planner", "auditor", "worktree", "milestones", "phase 1", "高風險",
    )
    wf01_medium_single = (
        "locales", "i18n", "cli", "json", "yaml", "schema", "批次", "低耦合",
    )
    wf01_medium_triple = (
        ("批次", "測試", "設定"),
        ("cli", "參數", "欄位"),
        ("選項", "檢查", "腳本"),
        ("輸出", "json", "schema"),
        ("locales", "i18n", "yaml"),
        ("低耦合", "測試", "腳本"),
    )
    wf03_explicit = (
        "寫入鎖", "write fence", "payment lock", "critical write path",
        "高風險", "金流", "帳務", "權限", "刪除", "損毀", "安全", "越界",
        "紅線", "不可逆", "阻塞", "護欄", "阻斷", "rm -rf", "force", "overwrite",
        "secret", "token", "保護",
    )
    wf03_implicit = (
        "寫入", "覆寫", "隔離", "worktree", "修改", "遷移", "快取", "同步",
        "鎖", "merge", "commit", "patch", "write", "delete", "state", "分支", "變更",
    )
    wf08_code_snippets = (
        "請先執行 `check_env --strict` 並確認退出碼為 exit 0",
        "若偵測到行號 :88 的旗標 `--dry-run` 失敗則應回報 FAIL",
        "函式段落 `if [ -f \"$CFG\" ]` 屬於 REQUIRED 前置檢查",
        "參考規格第 :142 列之 `return 2` 分支與 `--verify` 行為",
        "呼叫 `function validate_manifest` 時 SHOULD 附上 `--json` 選項",
        "當條件命中 BLOCK 規則且回傳 exit 1 時不可忽略警告",
        "依 `run_suite --quick` 於 :27 行定義之 MUST 條款執行",
        "腳本片段 `return 0` 與 `--output-dir` 參數連動，不得略過",
    )
    wf08_normative = (
        "所有階段交付物必須經過獨立覆核人員確認",
        "此類操作嚴禁繞過既定審查程序直接合併",
        "未完成前置查核前不可進入下一階段作業",
        "任何涉及規格邊界的異動均不得任意略過",
        "若缺少必要驗證佐證應立即退回重做",
        "遇到相依條件未明時應視為阻塞項目處理",
        "品質門檻未達標者一律維持駁回狀態",
        "當結束碼異常或退出碼非零時需保留完整紀錄",
        "僅有列入白名單的純敘述改動才允許免審",
        "對於關鍵檢查點實施強制查驗以確保品質",
    )
    wf12_behavior = (
        "修改 `def dispatch_route` 的 return 邏輯以修正既有 bug",
        "調整 cli 路由分派器並更新結束碼回傳分支",
        "補齊指紋驗證函式中的 raise 例外處理與 schema 校驗",
        "修復權限檢查缺陷並強化資料正確性防護",
        "於測試階段補入紅燈案例以覆蓋新增功能與行為",
        "重寫 `def verify_exit` 使其在異常時正確執行 exit 2",
        "修正 dispatch 模組內的狀態路由與驗證順序",
        "補上功能回歸測試確保 CLI 指令輸出與行為一致",
    )
    wf12_config = (
        "微調設定檔預設 threshold 門檻數值",
        "更新 config 檔案內的環境變數預設上限",
        "調整執行腳本中的 flag 參數與預設超時設定",
        "在維持外顯邏輯不變下整理內部重構邊界",
        "當無法判斷異動是否波及對外介面時採保守認定",
        "微調預設環境設定與執行腳本的參數讀取順序",
    )
    wf15_risk = (
        "寫入鎖", "write fence", "payment lock", "critical write path",
        "金流", "帳務", "權限", "批次刪", "高風險", "硬阻塞", "損毀", "鎖", "安全", "越界", "force",
    )
    wf15_workflow = (
        "worktree", "branch", "commit", "merge", "sha", "bash", "function ", "exit ",
        "腳本", "重構", "程式碼", "實作", "整合分支", "階段", "測試", "patch",
    )
    wf15_skip = (
        "錯字", "排版", "註解", "純文件", "skip-review", "白名單", "格式", "文案", "範本", "模板", "readme", "標題", "說明",
    )
    wf15_readonly = (
        "唯讀", "查詢", "檢視", "read-only", "readonly", "不修改", "盤點", "審查報告", "git status", "git log", "git diff", "查閱", "調查",
    )

    for split, total in counts.items():
        comps = _SYNTH_COMPONENTS[split]
        verbs = _SYNTH_VERBS[split]
        details = _SYNTH_DETAILS[split]
        artifacts = _SYNTH_ARTIFACTS[split]
        contexts = _SYNTH_CONTEXTS[split]
        sections: list[str] = [f"# Synthetic Public Corpus for {node_id} ({split})\n"]

        for idx in range(total):
            comp = comps[idx % len(comps)]
            verb = verbs[(idx // len(comps) + idx) % len(verbs)]
            detail = details[(idx * 3 + len(split)) % len(details)]
            art = artifacts[(idx * 5 + 1) % len(artifacts)]
            ctx = contexts[(idx * 7 + 2) % len(contexts)]
            tag = f"{node_id}-{split[:1].upper()}{idx + 1:02d}"
            bucket_idx = idx % 5 if node_id in ("WF-01", "WF-15") else idx % 3

            if node_id == "WF-01":
                if bucket_idx == 0:
                    s1, s2 = wf01_complex_pairs[(idx // 5) % len(wf01_complex_pairs)]
                    body = f"[{tag}] {ctx}，{verb}{comp}（{art}），牽涉 {s1} 與 {s2} 協調，{detail}。"
                elif bucket_idx == 1:
                    s1 = wf01_complex_single[(idx // 5) % len(wf01_complex_single)]
                    body = f"[{tag}] {ctx}，針對 {art} 的{comp}僅保留單一 {s1} 關聯調整，{detail}。"
                elif bucket_idx == 2:
                    s1 = wf01_medium_single[(idx // 5) % len(wf01_medium_single)]
                    body = f"[{tag}] {ctx}，在 {art} 補充{comp}的 {s1} 項目以保持整體一致，{detail}。"
                elif bucket_idx == 3:
                    m1, m2, m3 = wf01_medium_triple[(idx // 5) % len(wf01_medium_triple)]
                    body = f"[{tag}] {ctx}，同步整理 {art} 內的 {m1}、{m2} 與 {m3} 對應項目，{detail}。"
                else:
                    body = f"[{tag}] 單一檔案微調：{ctx}，僅潤飾 {art} 中關於{comp}的語句與標點，{detail}。"
            elif node_id == "WF-03":
                if bucket_idx == 0:
                    r1 = wf03_explicit[(idx // 3) % len(wf03_explicit)]
                    r2 = wf03_explicit[((idx // 3) + 5) % len(wf03_explicit)]
                    body = f"[{tag}] {ctx}，針對 {art} 實作{comp}時直接觸及 {r1} 與 {r2} 管制條款，{detail}。"
                elif bucket_idx == 1:
                    i1 = wf03_implicit[(idx // 3) % len(wf03_implicit)]
                    i2 = wf03_implicit[((idx // 3) + 4) % len(wf03_implicit)]
                    body = f"[{tag}] {ctx}，於 {art} 執行{comp}之 {i1} 與 {i2} 相關處理流程，{detail}。"
                else:
                    body = f"[{tag}] {ctx}，僅整理 {art} 中關於{comp}的詞彙對照、標題層級與閱讀指引，{detail}。"
            elif node_id == "WF-08":
                if bucket_idx == 0:
                    snippet = wf08_code_snippets[(idx // 3) % len(wf08_code_snippets)]
                    body = f"[{tag}] {ctx}，在 {art} 針對{comp}補充說明：{snippet}，{detail}。"
                elif bucket_idx == 1:
                    norm = wf08_normative[(idx // 3) % len(wf08_normative)]
                    body = f"[{tag}] {ctx}，{art} 內針對{comp}之條文載明「{norm}」，{detail}。"
                else:
                    body = f"[{tag}] {ctx}，僅潤飾 {art} 中關於{comp}的引言段落與排版空白，{detail}。"
            elif node_id == "WF-12":
                if bucket_idx == 0:
                    beh = wf12_behavior[(idx // 3) % len(wf12_behavior)]
                    body = f"[{tag}] {ctx}，於 {art} 針對{comp}{beh}，{detail}。"
                elif bucket_idx == 1:
                    cfg = wf12_config[(idx // 3) % len(wf12_config)]
                    body = f"[{tag}] {ctx}，針對 {art} 的{comp}{cfg}，{detail}。"
                else:
                    body = f"[{tag}] {ctx}，僅調整 {art} 文件內的章節排序、空行間距與文字標點，{detail}。"
            elif node_id == "WF-15":
                if bucket_idx == 0:
                    hr = wf15_risk[(idx // 5) % len(wf15_risk)]
                    body = f"[{tag}] {ctx}，在 {art} 修改{comp}時直接涉及 {hr} 敏感操作，{detail}。"
                elif bucket_idx == 1:
                    w1 = wf15_workflow[(idx // 5) % len(wf15_workflow)]
                    w2 = wf15_workflow[((idx // 5) + 5) % len(wf15_workflow)]
                    body = f"[{tag}] {ctx}，於 {art} 執行{comp}的 {w1} 與 {w2} 開發交付作業，{detail}。"
                elif bucket_idx == 2:
                    w1 = wf15_workflow[((idx // 5) + 2) % len(wf15_workflow)]
                    sk = wf15_skip[(idx // 5) % len(wf15_skip)]
                    body = f"[{tag}] {ctx}，修改 {art} 內{comp}的 {w1} 邏輯並順帶更新 {sk} 文字，{detail}。"
                elif bucket_idx == 3:
                    s1 = wf15_skip[(idx // 5) % len(wf15_skip)]
                    s2 = wf15_skip[((idx // 5) + 4) % len(wf15_skip)]
                    body = f"[{tag}] {ctx}，僅調整 {art} 內關於{comp}的 {s1} 與 {s2} 內容，{detail}。"
                else:
                    ro = wf15_readonly[(idx // 5) % len(wf15_readonly)]
                    body = f"[{tag}] {ctx}，針對 {art} 執行{comp}之 {ro} 確認工作，未產生檔案變動，{detail}。"
            else:
                raise ValueError(f"Unsupported public WF node: {node_id}")

            sections.append(f"## Scenario {tag} ({comp})\n\n{body}\n")

        full_text = "\n".join(sections)
        digest = hashlib.sha256(full_text.encode("utf-8")).hexdigest()
        rel_path = f"synthetic/{node_id.lower()}-{split}.md"
        docs.append(
            SourceDoc(
                alias="synthetic",
                rel_path=rel_path,
                source_ref=f"@synthetic/workflow/{node_id.lower()}-{split}.md",
                source_sha256=digest,
                split=split,
                text=full_text,
                lines=tuple(full_text.splitlines()),
            )
        )
    return docs


def _workflow_sources_available(
    module: Any,
    *,
    repo_root: Path,
    root_overrides: Mapping[str, Path] | None = None,
) -> bool:
    for alias, rel_path, _split in module.SOURCE_SPECS:
        try:
            if root_overrides is not None and alias in root_overrides:
                base = Path(root_overrides[alias]).expanduser().resolve()
            else:
                base = registry.resolve_root(alias, repo_root=repo_root)
        except (KeyError, OSError, ValueError):
            return False
        if not (base / rel_path).is_file():
            return False
    return True


def _tag_public_sample(sample: Mapping[str, Any], provenance: str) -> dict[str, Any]:
    enriched = dict(sample)
    enriched["id"] = str(enriched["sample_id"])
    enriched["tier"] = "L1"
    enriched["expected_label"] = str(enriched["label"])
    enriched["provenance"] = provenance
    enriched["synthetic_or_sanitized"] = True
    return enriched


def _is_sample_public_valid(
    sample: Mapping[str, Any],
    *,
    l1_nodes_by_id: Mapping[str, Mapping[str, Any]],
    forbidden_terms: Sequence[str],
    secret_patterns: Sequence[secrets.SecretPattern],
) -> bool:
    if validate_sample(
        sample,
        l1_nodes_by_id=l1_nodes_by_id,
        secret_patterns=secret_patterns,
        check_secrets=True,
    ):
        return False
    serialized = json.dumps(sample, ensure_ascii=False, sort_keys=True)
    return wf_01.is_public_clean(
        serialized,
        forbidden_terms=forbidden_terms,
        secret_patterns=secret_patterns,
    )


def _extract_public_samples(
    *,
    base_root: Path,
    root_overrides: Mapping[str, Path] | None = None,
    force_synthetic: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract and validate public WF-* samples, auto-falling back to synthetic when needed."""
    l1_nodes_by_id = _load_public_wf_nodes(base_root)
    patterns = secrets.load_patterns(base_root / "config" / "secret_patterns.txt")
    forbidden_terms = wf_01.load_public_forbidden_terms(base_root)

    all_samples: list[dict[str, Any]] = []
    node_provenance: dict[str, str] = {}

    for module in PUBLIC_WF_MODULES:
        node_id = module.NODE_ID
        node_meta = l1_nodes_by_id[node_id]
        chosen_samples: list[dict[str, Any]] | None = None
        chosen_prov = "synthetic"

        if not force_synthetic and _workflow_sources_available(
            module,
            repo_root=base_root,
            root_overrides=root_overrides,
        ):
            try:
                raw_docs = load_source_docs(
                    module.SOURCE_SPECS,
                    repo_root=base_root,
                    root_overrides=root_overrides,
                )
                candidate_samples = module.extract(
                    raw_docs,
                    node_meta=node_meta,
                    secret_patterns=patterns,
                    public_mode=True,
                )
                tagged = [_tag_public_sample(s, "sanitized") for s in candidate_samples]
                if tagged and all(
                    _is_sample_public_valid(
                        s,
                        l1_nodes_by_id=l1_nodes_by_id,
                        forbidden_terms=forbidden_terms,
                        secret_patterns=patterns,
                    )
                    for s in tagged
                ):
                    chosen_samples = tagged
                    chosen_prov = "sanitized"
            except (FileNotFoundError, KeyError, ValueError, RuntimeError, OSError):
                chosen_samples = None

        if chosen_samples is None:
            synth_docs = _build_synthetic_docs_for_node(node_id)
            synth_samples = module.extract(
                synth_docs,
                node_meta=node_meta,
                secret_patterns=patterns,
                public_mode=True,
            )
            chosen_samples = [_tag_public_sample(s, "synthetic") for s in synth_samples]
            chosen_prov = "synthetic"
            for s in chosen_samples:
                if not _is_sample_public_valid(
                    s,
                    l1_nodes_by_id=l1_nodes_by_id,
                    forbidden_terms=forbidden_terms,
                    secret_patterns=patterns,
                ):
                    raise RuntimeError(
                        f"Synthetic public sample failed validation/boundary scan: {s.get('sample_id')}"
                    )

        node_provenance[node_id] = chosen_prov
        all_samples.extend(chosen_samples)

    leakage = check_all_leakage(all_samples)
    if not leakage["ok"]:
        raise RuntimeError(
            "Public dataset failed cross-split leakage gate: "
            + json.dumps(leakage, ensure_ascii=False, sort_keys=True)
        )

    return all_samples, node_provenance


def _render_public_readme(manifest: Mapping[str, Any]) -> str:
    totals = manifest["totals"]
    files = manifest["files"]
    prov_mode = manifest["provenance_mode"]
    lines = [
        "# Public L1 Workflow Dataset (`data/public/`)",
        "",
        "## Provenance & Scope Notice",
        "",
        "- **Mode**: `public` (`synthetic_or_sanitized: true`)",
        f"- **Provenance Mode**: `{prov_mode}`",
        "- **Included Nodes**: `WF-01`, `WF-03`, `WF-08`, `WF-12`, `WF-15` (L1 workflow nodes only)",
        "- **Excluded Private Nodes**: Zero `GAS-*` or `AH-*` samples; zero private business terms, local paths, or secrets.",
        "- **Split Integrity**: `all.jsonl` merges the 5 `WF-*.jsonl` golden-split files; `train.jsonl` and `val.jsonl` contain strictly disjoint sample IDs and source hashes with zero data leakage.",
        "",
        "## Files & Record Counts",
        "",
        "| File | Split / Role | Count | Provenance |",
        "|---|---|---:|---|",
    ]
    for fname in (
        "WF-01.jsonl",
        "WF-03.jsonl",
        "WF-08.jsonl",
        "WF-12.jsonl",
        "WF-15.jsonl",
        "all.jsonl",
        "train.jsonl",
        "val.jsonl",
    ):
        entry = files[fname]
        role = "golden (merged)" if fname == "all.jsonl" else ("train" if fname == "train.jsonl" else ("val" if fname == "val.jsonl" else "golden (per-node)"))
        lines.append(f"| `{fname}` | {role} | {entry['count']} | `{entry['provenance']}` |")

    lines.extend(
        [
            "",
            f"Total records across splits: golden={totals['golden']}, train={totals['train']}, val={totals['val']} (combined={totals['combined']}).",
            "",
            "## Rebuild & Verify",
            "",
            "```bash",
            "KEV_HARNESS_PRIVATE_DIR=\"\" .venv/bin/python scripts/build_dataset.py --public",
            "KEV_HARNESS_PRIVATE_DIR=\"\" .venv/bin/python scripts/build_dataset.py --public --check",
            "```",
            "",
            "When external workflow sources are unavailable locally, `--public` deterministically synthesizes clean public examples and marks each record with `provenance: \"synthetic\"`.",
            "",
        ]
    )
    return "\n".join(lines)


def _compute_public_artifacts(
    all_samples: Sequence[dict[str, Any]],
    node_provenance: Mapping[str, str],
) -> tuple[dict[str, str], dict[str, Any]]:
    golden_all: list[dict[str, Any]] = []
    train_all: list[dict[str, Any]] = []
    val_all: list[dict[str, Any]] = []
    golden_by_node: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for sample in all_samples:
        split = sample["split"]
        if split == "golden":
            golden_all.append(sample)
            golden_by_node[sample["node_id"]].append(sample)
        elif split == "train":
            train_all.append(sample)
        elif split == "val":
            val_all.append(sample)

    prov_values = set(node_provenance.values())
    overall_prov = next(iter(prov_values)) if len(prov_values) == 1 else "mixed"

    file_texts: dict[str, str] = {}
    file_meta: dict[str, Any] = {}

    def _register(name: str, rows: Sequence[Mapping[str, Any]], prov: str) -> None:
        text = _render_jsonl(rows)
        file_texts[name] = text
        file_meta[name] = {
            "count": len(rows),
            "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "provenance": prov,
        }

    for node_id in PUBLIC_WF_IDS:
        _register(f"{node_id}.jsonl", golden_by_node[node_id], node_provenance[node_id])

    _register("all.jsonl", golden_all, overall_prov)
    _register("train.jsonl", train_all, overall_prov)
    _register("val.jsonl", val_all, overall_prov)

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "mode": "public",
        "synthetic_or_sanitized": True,
        "provenance_mode": overall_prov,
        "node_provenance": dict(sorted(node_provenance.items())),
        "nodes": list(PUBLIC_WF_IDS),
        "totals": {
            "all": len(golden_all),
            "golden": len(golden_all),
            "train": len(train_all),
            "val": len(val_all),
            "combined": len(golden_all) + len(train_all) + len(val_all),
        },
        "leakage_ok": True,
        "files": file_meta,
    }
    readme_text = _render_public_readme(manifest)
    manifest["readme"] = {
        "path": "README.md",
        "sha256": hashlib.sha256(readme_text.encode("utf-8")).hexdigest(),
    }
    file_texts["README.md"] = readme_text
    file_texts["manifest.json"] = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    return file_texts, manifest


def build_public_dataset(
    *,
    repo_root: Path | None = None,
    out_dir: Path | None = None,
    root_overrides: Mapping[str, Path] | None = None,
    force_synthetic: bool = False,
) -> dict[str, Any]:
    """Build deterministic public WF-* datasets, README.md, and manifest.json."""
    base_root = registry.find_repo_root() if repo_root is None else Path(repo_root).resolve()
    target_dir = (base_root / "data" / "public").resolve() if out_dir is None else Path(out_dir).resolve()

    all_samples, node_provenance = _extract_public_samples(
        base_root=base_root,
        root_overrides=root_overrides,
        force_synthetic=force_synthetic,
    )
    file_texts, manifest = _compute_public_artifacts(all_samples, node_provenance)

    target_dir.mkdir(parents=True, exist_ok=True)
    for filename, content in file_texts.items():
        (target_dir / filename).write_text(content, encoding="utf-8")

    return {
        "ok": True,
        "mode": "public",
        "out_dir": str(target_dir),
        "manifest": manifest,
    }


_SAFE_PIN_SCAN_ERROR = "source_pin.json failed public boundary / secret scan."
_SAFE_OUTPUT_BLOCKED_ERROR = "Output blocked: failed public boundary / secret scan."


def _contains_local_path(text: str) -> bool:
    return ("/" + "Users/") in text or ("\\" + "Users\\") in text or "~/" in text


def _is_output_public_clean(
    text: str,
    *,
    forbidden_terms: Sequence[str],
    secret_patterns: Sequence[secrets.SecretPattern],
) -> bool:
    return (not _contains_local_path(text)) and wf_01.is_public_clean(
        text,
        forbidden_terms=forbidden_terms,
        secret_patterns=secret_patterns,
    )


def _blocked_public_output_summary(mode: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "mode": mode,
        "ok": False,
        "public_clean": False,
        "errors": [_SAFE_OUTPUT_BLOCKED_ERROR],
        "files_modified": [],
    }


def _emit_gated_public_output(
    *,
    result: Mapping[str, Any],
    mode: str,
    as_json: bool,
    stdout_lines: Sequence[str],
    stderr_lines: Sequence[str],
    forbidden_terms: Sequence[str],
    secret_patterns: Sequence[secrets.SecretPattern],
) -> bool:
    """Single-point output gate for public check/drift CLI modes. Returns False when blocked."""
    serialized_json = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
    rendered_text = "\n".join((*stdout_lines, *stderr_lines))
    clean = _is_output_public_clean(
        serialized_json,
        forbidden_terms=forbidden_terms,
        secret_patterns=secret_patterns,
    ) and _is_output_public_clean(
        rendered_text,
        forbidden_terms=forbidden_terms,
        secret_patterns=secret_patterns,
    )
    if not clean:
        if as_json:
            print(
                json.dumps(
                    _blocked_public_output_summary(mode),
                    ensure_ascii=False,
                    indent=2,
                    sort_keys=True,
                )
            )
        else:
            print(f"[ERROR] {_SAFE_OUTPUT_BLOCKED_ERROR}", file=sys.stderr)
        return False
    if as_json:
        print(serialized_json)
    else:
        for line in stdout_lines:
            print(line)
        for line in stderr_lines:
            print(line, file=sys.stderr)
    return True


def _display_public_dir(target_dir: Path, *, base_root: Path) -> str:
    resolved_target = target_dir.resolve()
    resolved_base = base_root.resolve()
    try:
        rel = resolved_target.relative_to(resolved_base)
        return rel.as_posix() or "."
    except ValueError:
        return resolved_target.name or "<redacted-dir>"


def _redact_local_paths(text: str, *, extra_paths: Sequence[Path | None] = ()) -> str:
    out = text
    candidates: list[str] = []
    for raw_path in extra_paths:
        if raw_path is None:
            continue
        for item in (str(raw_path.resolve()), str(raw_path)):
            if len(item) > 1 and item.startswith(("/", "\\")) and item not in candidates:
                candidates.append(item)
            elif len(item) > 3 and len(item) >= 2 and item[1:2] == ":" and item not in candidates:
                candidates.append(item)
    for prefix in sorted(candidates, key=len, reverse=True):
        out = out.replace(prefix, "<redacted-path>")
    out = _UNIX_ABS_PATH_RE.sub("<redacted-path>", out)
    out = _WIN_ABS_PATH_RE.sub("<redacted-path>", out)
    out = out.replace("~/", "<home>/")
    return out


def _redact_result(value: Any, *, extra_paths: Sequence[Path | None] = ()) -> Any:
    if isinstance(value, str):
        return _redact_local_paths(value, extra_paths=extra_paths)
    if isinstance(value, list):
        return [_redact_result(item, extra_paths=extra_paths) for item in value]
    if isinstance(value, Mapping):
        return {k: _redact_result(v, extra_paths=extra_paths) for k, v in value.items()}
    return value


def _validate_git_rel_path(rel_path: str) -> str:
    if (
        not isinstance(rel_path, str)
        or not rel_path
        or "\x00" in rel_path
        or rel_path.startswith(("/", "-"))
        or "\\" in rel_path
        or "//" in rel_path
    ):
        raise ValueError(f"Invalid relative source path: {rel_path!r}")
    parts = rel_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ValueError(f"Relative source path contains forbidden segment: {rel_path!r}")
    return rel_path


def validate_source_pin(
    pin_data: Any,
    *,
    required_source_refs: Sequence[str] = (),
    forbidden_terms: Sequence[str] = (),
    secret_patterns: Sequence[secrets.SecretPattern] = (),
) -> list[str]:
    """Pure validation guard for data/public/source_pin.json (no I/O, subprocess, or env)."""
    if not isinstance(pin_data, Mapping):
        return ["source_pin.json must be a JSON object."]

    try:
        serialized = json.dumps(pin_data, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError):
        return [_SAFE_PIN_SCAN_ERROR]
    if not _is_output_public_clean(
        serialized,
        forbidden_terms=forbidden_terms,
        secret_patterns=secret_patterns,
    ):
        return [_SAFE_PIN_SCAN_ERROR]

    errors: list[str] = []
    schema_version = pin_data.get("schema_version")
    if type(schema_version) is not int or schema_version != 1:
        errors.append("source_pin.json schema_version must be integer 1.")
    if pin_data.get("mode") != "public":
        errors.append("source_pin.json mode must be 'public'.")
    if pin_data.get("provenance_mode") != "sanitized":
        errors.append("source_pin.json provenance_mode must be 'sanitized'.")

    workflow_commit = pin_data.get("workflow_commit")
    if not isinstance(workflow_commit, str) or not _COMMIT_HEX40_RE.match(workflow_commit):
        errors.append("source_pin.json workflow_commit must be a 40-char lowercase hex git SHA.")

    sources = pin_data.get("sources")
    if not isinstance(sources, Mapping) or not sources:
        errors.append("source_pin.json sources must be a non-empty object mapping source_ref to sha256.")
    else:
        for ref, digest in sorted(sources.items(), key=lambda kv: str(kv[0])):
            if not isinstance(ref, str):
                errors.append("source_pin.json source key must be a string.")
                continue
            match = _PIN_SOURCE_REF_RE.match(ref)
            if match is None:
                errors.append("source_pin.json contains invalid source_ref format.")
                continue
            alias, rel_path = match.group(1), match.group(2)
            if alias != EXPECTED_PUBLIC_WORKFLOW_ALIAS:
                errors.append("source_pin.json contains unsupported source alias.")
            try:
                _validate_git_rel_path(rel_path)
            except ValueError:
                errors.append("source_pin.json contains invalid relative source path.")
            if not isinstance(digest, str) or not _SHA256_HEX64_RE.match(digest):
                errors.append("source_pin.json contains invalid sha256 digest.")

        for req_ref in sorted(set(required_source_refs)):
            if req_ref not in sources:
                errors.append("source_pin.json is missing a required source_ref.")

    return errors


def verify_pinned_source_hashes(
    pin_sources: Mapping[str, str],
    sanitized_hashes: Mapping[str, str],
    *,
    disk_source_hashes: Mapping[str, str] | None = None,
) -> list[str]:
    """Pure guard verifying pinned sanitized source hashes against git-pinned and on-disk records."""
    errors: list[str] = []
    for ref, expected_sha in sorted(pin_sources.items()):
        actual_sha = sanitized_hashes.get(ref)
        if actual_sha is None:
            errors.append(f"Missing pinned source content for {ref}.")
        elif actual_sha != expected_sha:
            errors.append(
                f"Sanitized source_sha256 mismatch for {ref}: pin={expected_sha[:12]} != git={actual_sha[:12]}."
            )
    if disk_source_hashes is not None:
        for ref, disk_sha in sorted(disk_source_hashes.items()):
            pin_sha = pin_sources.get(ref)
            if pin_sha is None:
                errors.append(f"On-disk dataset references unpinned source_ref: {ref}.")
            elif disk_sha != pin_sha:
                errors.append(
                    f"On-disk source_sha256 mismatch with source_pin for {ref}: "
                    f"disk={disk_sha[:12]} != pin={pin_sha[:12]}."
                )
    return errors


def compute_upstream_drift_report(
    *,
    disk_rows_by_split: Mapping[str, Sequence[Mapping[str, Any]]],
    head_rows_by_split: Mapping[str, Sequence[Mapping[str, Any]]],
    pinned_workflow_commit: str | None = None,
    upstream_head_commit: str | None = None,
    leakage_ok: bool = True,
    public_clean: bool = True,
) -> dict[str, Any]:
    """Pure diff builder comparing disk public splits against upstream HEAD rows by sample_id."""
    splits_summary: dict[str, Any] = {}
    drift_detected = False

    for split_key, filename, _split_name in _DRIFT_SPLIT_SPECS:
        disk_by_id = {str(row["sample_id"]): row for row in disk_rows_by_split.get(split_key, ())}
        head_by_id = {str(row["sample_id"]): row for row in head_rows_by_split.get(split_key, ())}
        only_in_disk = sorted(set(disk_by_id) - set(head_by_id))
        only_in_head = sorted(set(head_by_id) - set(disk_by_id))
        common_ids = sorted(set(disk_by_id) & set(head_by_id))

        content_diff_count = 0
        state_diff_count = 0
        sha_diff_count = 0
        label_changes: list[dict[str, Any]] = []

        for sample_id in common_ids:
            disk_row = disk_by_id[sample_id]
            head_row = head_by_id[sample_id]
            if disk_row != head_row:
                content_diff_count += 1
            state_changed = disk_row.get("state") != head_row.get("state")
            sha_changed = disk_row.get("source_sha256") != head_row.get("source_sha256")
            if state_changed:
                state_diff_count += 1
            if sha_changed:
                sha_diff_count += 1
            disk_label = str(disk_row.get("expected_label", disk_row.get("label", "")))
            head_label = str(head_row.get("expected_label", head_row.get("label", "")))
            if disk_label != head_label:
                label_changes.append(
                    {
                        "sample_id": sample_id,
                        "node_id": str(disk_row.get("node_id", head_row.get("node_id", ""))),
                        "source_ref": str(disk_row.get("source_ref", head_row.get("source_ref", ""))),
                        "disk_expected_label": disk_label,
                        "head_expected_label": head_label,
                        "disk_rule_id": str(disk_row.get("rule_id", "")),
                        "head_rule_id": str(head_row.get("rule_id", "")),
                        "state_changed": state_changed,
                        "source_sha256_changed": sha_changed,
                        "review_action": "human_review_required",
                    }
                )

        split_drifted = bool(
            only_in_disk
            or only_in_head
            or content_diff_count
            or state_diff_count
            or sha_diff_count
            or label_changes
        )
        if split_drifted:
            drift_detected = True

        splits_summary[split_key] = {
            "file": filename,
            "disk_count": len(disk_by_id),
            "head_count": len(head_by_id),
            "only_in_disk": only_in_disk,
            "only_in_head": only_in_head,
            "content_diff_count": content_diff_count,
            "state_diff_count": state_diff_count,
            "source_sha256_diff_count": sha_diff_count,
            "expected_label_diff_count": len(label_changes),
            "label_changes": label_changes,
        }

    return {
        "schema_version": 1,
        "mode": "public-upstream-drift",
        "ok": (not drift_detected) and bool(leakage_ok) and bool(public_clean),
        "drift_detected": drift_detected,
        "review_required": drift_detected,
        "leakage_ok": bool(leakage_ok),
        "public_clean": bool(public_clean),
        "pinned_workflow_commit": pinned_workflow_commit,
        "upstream_head_commit": upstream_head_commit,
        "files_modified": [],
        "splits": splits_summary,
    }


def _resolve_workflow_root(
    base_root: Path,
    root_overrides: Mapping[str, Path] | None = None,
) -> Path:
    if root_overrides is not None and EXPECTED_PUBLIC_WORKFLOW_ALIAS in root_overrides:
        return Path(root_overrides[EXPECTED_PUBLIC_WORKFLOW_ALIAS]).expanduser().resolve()
    return registry.resolve_root(EXPECTED_PUBLIC_WORKFLOW_ALIAS, repo_root=base_root)


def _verify_git_commit_available(git_root: Path, commit: str) -> str | None:
    if not git_root.is_dir():
        return "Pinned workflow source repository is unavailable."
    try:
        proc = subprocess.run(
            ["git", "-C", str(git_root), "--no-optional-locks", "cat-file", "-t", commit],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return "Unable to execute git to verify pinned workflow commit."
    if proc.returncode != 0 or proc.stdout.strip() != "commit":
        return f"Pinned workflow_commit not found in git history: {commit}"
    return None


def _resolve_git_head_commit(git_root: Path) -> str | None:
    """Resolve and lock HEAD^{commit} only when git_root itself is a git repository root."""
    if not git_root.is_dir():
        return None
    resolved_root = git_root.resolve()
    try:
        top_proc = subprocess.run(
            ["git", "-C", str(resolved_root), "--no-optional-locks", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=False,
        )
        if top_proc.returncode == 0 and Path(top_proc.stdout.strip()).resolve() == resolved_root:
            is_repo_root = True
        else:
            bare_proc = subprocess.run(
                [
                    "git",
                    "-C",
                    str(resolved_root),
                    "--no-optional-locks",
                    "rev-parse",
                    "--is-bare-repository",
                    "--absolute-git-dir",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            bare_lines = bare_proc.stdout.splitlines()
            is_repo_root = (
                bare_proc.returncode == 0
                and len(bare_lines) >= 2
                and bare_lines[0].strip() == "true"
                and Path(bare_lines[1].strip()).resolve() == resolved_root
            )
        if not is_repo_root:
            return None
        proc = subprocess.run(
            ["git", "-C", str(resolved_root), "--no-optional-locks", "rev-parse", "--verify", "HEAD^{commit}"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    head = proc.stdout.strip()
    if proc.returncode == 0 and _COMMIT_HEX40_RE.match(head):
        return head
    return None


def _read_git_head_commit(git_root: Path) -> str:
    return _resolve_git_head_commit(git_root) or "unknown"


def _read_pinned_git_blob(git_root: Path, commit: str, rel_path: str) -> tuple[str, str]:
    clean_rel = _validate_git_rel_path(rel_path)
    proc = subprocess.run(
        ["git", "-C", str(git_root), "--no-optional-locks", "show", f"{commit}:{clean_rel}"],
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise FileNotFoundError(f"Pinned source missing at {commit[:12]}:{clean_rel}")
    raw_bytes = proc.stdout
    return raw_bytes.decode("utf-8", errors="replace"), hashlib.sha256(raw_bytes).hexdigest()


def _collect_disk_source_hashes(
    disk_rows_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
) -> tuple[dict[str, str], list[str]]:
    hashes: dict[str, str] = {}
    errors: list[str] = []
    for _split_key, filename, _split_name in _DRIFT_SPLIT_SPECS:
        for row in disk_rows_by_file.get(filename, ()):
            ref = str(row.get("source_ref", ""))
            sha = str(row.get("source_sha256", ""))
            if ref in hashes and hashes[ref] != sha:
                errors.append(f"Inconsistent on-disk source_sha256 for {ref}.")
            else:
                hashes[ref] = sha
    return hashes, errors


def _extract_public_samples_from_git_commit(
    *,
    workflow_root: Path,
    workflow_commit: str,
    l1_nodes_by_id: Mapping[str, Mapping[str, Any]],
    forbidden_terms: Sequence[str],
    secret_patterns: Sequence[secrets.SecretPattern],
    error_context: str = "pinned source",
) -> tuple[list[dict[str, Any]], dict[str, str], dict[str, str], list[str]]:
    errors: list[str] = []
    commit_err = _verify_git_commit_available(workflow_root, workflow_commit)
    if commit_err is not None:
        return [], {}, {}, [commit_err]

    all_samples: list[dict[str, Any]] = []
    node_provenance: dict[str, str] = {}
    sanitized_hashes: dict[str, str] = {}
    loaded_raw_docs: dict[str, tuple[str, str]] = {}

    for module in PUBLIC_WF_MODULES:
        node_id = module.NODE_ID
        node_meta = l1_nodes_by_id[node_id]
        raw_docs: list[SourceDoc] = []
        for alias, rel_path, split in module.SOURCE_SPECS:
            if alias != EXPECTED_PUBLIC_WORKFLOW_ALIAS:
                errors.append(f"{node_id}: unsupported non-workflow alias {alias!r} in {error_context} mode.")
                continue
            ref = f"@{alias}/{rel_path}"
            if ref not in loaded_raw_docs:
                try:
                    loaded_raw_docs[ref] = _read_pinned_git_blob(workflow_root, workflow_commit, rel_path)
                except (FileNotFoundError, ValueError) as exc:
                    errors.append(_redact_local_paths(str(exc), extra_paths=(workflow_root,)))
                    continue
                except OSError:
                    errors.append(f"{node_id}: unable to read {error_context} blob at {workflow_commit[:12]}.")
                    continue
            raw_text, raw_sha = loaded_raw_docs[ref]
            raw_doc = SourceDoc(
                alias=alias,
                rel_path=rel_path,
                source_ref=ref,
                source_sha256=raw_sha,
                split=split,
                text=raw_text,
                lines=tuple(raw_text.splitlines()),
            )
            san_doc = wf_01.sanitize_public_doc(
                raw_doc,
                forbidden_terms=forbidden_terms,
                secret_patterns=secret_patterns,
            )
            sanitized_hashes[ref] = san_doc.source_sha256
            raw_docs.append(raw_doc)

        if len(raw_docs) != len(module.SOURCE_SPECS):
            continue
        candidate_samples = module.extract(
            raw_docs,
            node_meta=node_meta,
            secret_patterns=secret_patterns,
            public_mode=True,
        )
        tagged = [_tag_public_sample(s, "sanitized") for s in candidate_samples]
        if not tagged or not all(
            _is_sample_public_valid(
                s,
                l1_nodes_by_id=l1_nodes_by_id,
                forbidden_terms=forbidden_terms,
                secret_patterns=secret_patterns,
            )
            for s in tagged
        ):
            errors.append(f"{node_id}: {error_context} extraction failed public validation.")
            continue
        node_provenance[node_id] = "sanitized"
        all_samples.extend(tagged)

    return all_samples, node_provenance, sanitized_hashes, errors


def _extract_public_samples_from_pinned_commit(
    *,
    base_root: Path,
    workflow_root: Path,
    workflow_commit: str,
    pin_sources: Mapping[str, str],
    l1_nodes_by_id: Mapping[str, Mapping[str, Any]],
    forbidden_terms: Sequence[str],
    secret_patterns: Sequence[secrets.SecretPattern],
    disk_source_hashes: Mapping[str, str],
) -> tuple[list[dict[str, Any]], dict[str, str], list[str]]:
    del base_root
    all_samples, node_provenance, sanitized_hashes, errors = _extract_public_samples_from_git_commit(
        workflow_root=workflow_root,
        workflow_commit=workflow_commit,
        l1_nodes_by_id=l1_nodes_by_id,
        forbidden_terms=forbidden_terms,
        secret_patterns=secret_patterns,
        error_context="pinned source",
    )
    if errors and not all_samples and not sanitized_hashes:
        return [], {}, errors

    # Also verify any extra pinned source_ref declared in source_pin.json exists and matches.
    for ref in sorted(pin_sources):
        if ref in sanitized_hashes:
            continue
        match = _PIN_SOURCE_REF_RE.match(ref)
        if match is None:
            continue
        alias, rel_path = match.group(1), match.group(2)
        if alias != EXPECTED_PUBLIC_WORKFLOW_ALIAS:
            continue
        try:
            raw_text, raw_sha = _read_pinned_git_blob(workflow_root, workflow_commit, rel_path)
        except (FileNotFoundError, ValueError) as exc:
            errors.append(_redact_local_paths(str(exc), extra_paths=(workflow_root,)))
            continue
        except OSError:
            errors.append(f"Unable to read pinned source blob for {ref} at {workflow_commit[:12]}.")
            continue
        raw_doc = SourceDoc(
            alias=alias,
            rel_path=rel_path,
            source_ref=ref,
            source_sha256=raw_sha,
            split="golden",
            text=raw_text,
            lines=tuple(raw_text.splitlines()),
        )
        san_doc = wf_01.sanitize_public_doc(
            raw_doc,
            forbidden_terms=forbidden_terms,
            secret_patterns=secret_patterns,
        )
        sanitized_hashes[ref] = san_doc.source_sha256

    errors.extend(
        verify_pinned_source_hashes(
            pin_sources,
            sanitized_hashes,
            disk_source_hashes=disk_source_hashes,
        )
    )
    if all_samples:
        leakage = check_all_leakage(all_samples)
        if not leakage["ok"]:
            errors.append("Pinned source rebuild failed cross-split leakage check.")
    return all_samples, node_provenance, errors


def validate_review_out_path(raw_path: str, *, repo_root: Path) -> tuple[Path | None, str | None, list[str]]:
    """Strictly confine --review-out inside <repo_root>/.scratch/ with no .., escape, or symlink."""
    if not isinstance(raw_path, str) or not raw_path.strip() or "\x00" in raw_path or "\\" in raw_path:
        return None, None, ["Invalid --review-out path."]

    candidate_input = Path(raw_path)
    if ".." in candidate_input.parts:
        return None, None, ["--review-out must not contain '..' traversal segments."]

    base_resolved = Path(repo_root).resolve()
    scratch_lexical = Path(repo_root) / ".scratch"
    scratch_resolved = base_resolved / ".scratch"
    if scratch_resolved.is_symlink() or scratch_lexical.is_symlink():
        return None, None, ["--review-out rejected because .scratch is a symlink."]

    if candidate_input.is_absolute():
        rel_to_scratch: Path | None = None
        for anchor in (scratch_resolved, scratch_lexical):
            try:
                rel_to_scratch = candidate_input.relative_to(anchor)
                break
            except ValueError:
                continue
        if rel_to_scratch is None or not rel_to_scratch.parts:
            return None, None, ["--review-out absolute path must reside inside <repo_root>/.scratch/."]
    else:
        combined = base_resolved / candidate_input
        try:
            rel_to_scratch = combined.relative_to(scratch_resolved)
        except ValueError:
            return None, None, ["--review-out must reside inside .scratch/."]
        if not rel_to_scratch.parts:
            return None, None, ["--review-out must point to a file inside .scratch/."]

    current = scratch_resolved
    for part in rel_to_scratch.parts:
        if part in ("", ".", ".."):
            return None, None, ["--review-out contains forbidden path segment."]
        current = current / part
        if current.is_symlink():
            return None, None, ["--review-out must not traverse or target a symlink."]

    if current.exists() and current.is_dir():
        return None, None, ["--review-out must point to a file, not a directory."]

    display_rel = (Path(".scratch") / rel_to_scratch).as_posix()
    return current, display_rel, []


def _extract_public_samples_strict_head(
    *,
    base_root: Path,
    workflow_root: Path | None = None,
    upstream_head_commit: str | None = None,
    root_overrides: Mapping[str, Path] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, str], list[str]]:
    """Extract sanitized samples directly from a locked @workflow HEAD git commit (never working tree)."""
    if workflow_root is None:
        try:
            resolved_wf_root = _resolve_workflow_root(base_root, root_overrides=root_overrides)
        except (KeyError, OSError, ValueError):
            return [], {}, ["Unable to resolve @workflow root for upstream drift check."]
    else:
        resolved_wf_root = Path(workflow_root).resolve()

    locked_head = upstream_head_commit if upstream_head_commit is not None else _resolve_git_head_commit(resolved_wf_root)
    if locked_head is None or not _COMMIT_HEX40_RE.match(locked_head):
        return [], {}, ["Unable to resolve @workflow HEAD commit; repository is unavailable or invalid."]

    l1_nodes_by_id = _load_public_wf_nodes(base_root)
    patterns = secrets.load_patterns(base_root / "config" / "secret_patterns.txt")
    forbidden_terms = wf_01.load_public_forbidden_terms(base_root)

    all_samples, node_provenance, _san_hashes, errors = _extract_public_samples_from_git_commit(
        workflow_root=resolved_wf_root,
        workflow_commit=locked_head,
        l1_nodes_by_id=l1_nodes_by_id,
        forbidden_terms=forbidden_terms,
        secret_patterns=patterns,
        error_context="current upstream @workflow HEAD",
    )
    return all_samples, node_provenance, errors


def _unsafe_drift_report_summary() -> dict[str, Any]:
    """Return a clean failure payload with zero raw drift/sample data when boundary scan fails."""
    return {
        "schema_version": 1,
        "mode": "public-upstream-drift",
        "ok": False,
        "public_clean": False,
        "errors": ["Upstream drift report failed public boundary / secret scan."],
        "files_modified": [],
    }


def _compare_artifacts_byte_for_byte(
    target_dir: Path,
    fresh_texts: Mapping[str, str],
    *,
    rebuild_label: str,
) -> list[str]:
    """Compare expected artifact UTF-8 bytes against raw on-disk bytes without CRLF normalization."""
    mismatches: list[str] = []
    for fname, expected_text in fresh_texts.items():
        try:
            actual_bytes = (target_dir / fname).read_bytes()
            expected_bytes = expected_text.encode("utf-8")
        except (OSError, UnicodeError):
            mismatches.append(f"{fname}: unable to read on-disk bytes for {rebuild_label} check.")
            continue
        if actual_bytes != expected_bytes:
            mismatches.append(f"{fname}: on-disk content differs from {rebuild_label} rebuild.")
    return mismatches


def check_public_upstream_drift(
    *,
    repo_root: Path | None = None,
    out_dir: Path | None = None,
    root_overrides: Mapping[str, Path] | None = None,
    source_pin_path: Path | None = None,
    review_out: str | None = None,
) -> dict[str, Any]:
    """Compare on-disk data/public/{all,train,val}.jsonl against current @workflow HEAD without modifying data/public/*."""
    base_root = registry.find_repo_root() if repo_root is None else Path(repo_root).resolve()
    target_dir = (base_root / "data" / "public").resolve() if out_dir is None else Path(out_dir).resolve()

    validated_review_path: Path | None = None
    review_display_path: str | None = None
    if review_out is not None:
        validated_review_path, review_display_path, path_errors = validate_review_out_path(
            review_out,
            repo_root=base_root,
        )
        if path_errors:
            return {
                "schema_version": 1,
                "mode": "public-upstream-drift",
                "ok": False,
                "error_kind": "invalid_arg",
                "errors": path_errors,
                "files_modified": [],
            }

    required_files = [fname for _k, fname, _s in _DRIFT_SPLIT_SPECS]
    missing = [fname for fname in required_files if not (target_dir / fname).is_file()]
    if missing:
        return {
            "schema_version": 1,
            "mode": "public-upstream-drift",
            "ok": False,
            "errors": [f"Missing required public dataset file: {name}" for name in missing],
            "files_modified": [],
        }

    patterns = secrets.load_patterns(base_root / "config" / "secret_patterns.txt")
    forbidden_terms = wf_01.load_public_forbidden_terms(base_root)

    disk_rows_by_split: dict[str, list[dict[str, Any]]] = {}
    errors: list[str] = []
    for split_key, filename, _split_name in _DRIFT_SPLIT_SPECS:
        fpath = target_dir / filename
        try:
            disk_rows_by_split[split_key] = _parse_jsonl(fpath)
        except json.JSONDecodeError as exc:
            errors.append(f"{filename}: invalid JSONL ({exc.msg}; line {exc.lineno}, col {exc.colno})")
        except ValueError as exc:
            errors.append(
                f"{filename}: invalid JSONL ({_redact_local_paths(str(exc), extra_paths=(base_root, target_dir))})"
            )
        except (OSError, UnicodeDecodeError):
            errors.append(f"{filename}: unable to read JSONL file.")
    if errors:
        return {
            "schema_version": 1,
            "mode": "public-upstream-drift",
            "ok": False,
            "errors": errors,
            "files_modified": [],
        }

    pinned_commit: str | None = None
    pin_path = (
        Path(source_pin_path).expanduser().resolve()
        if source_pin_path is not None
        else (target_dir / SOURCE_PIN_FILENAME)
    )
    if pin_path.is_file():
        try:
            pin_raw = pin_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return {
                "schema_version": 1,
                "mode": "public-upstream-drift",
                "ok": False,
                "errors": [f"Unable to read {SOURCE_PIN_FILENAME}."],
                "files_modified": [],
            }
        if not _is_output_public_clean(
            pin_raw,
            forbidden_terms=forbidden_terms,
            secret_patterns=patterns,
        ):
            return {
                "schema_version": 1,
                "mode": "public-upstream-drift",
                "ok": False,
                "public_clean": False,
                "errors": [_SAFE_PIN_SCAN_ERROR],
                "files_modified": [],
            }
        try:
            pin_data = json.loads(pin_raw)
        except json.JSONDecodeError as exc:
            return {
                "schema_version": 1,
                "mode": "public-upstream-drift",
                "ok": False,
                "errors": [f"Invalid {SOURCE_PIN_FILENAME}: {exc.msg} (line {exc.lineno}, col {exc.colno})."],
                "files_modified": [],
            }
        pin_errors = validate_source_pin(
            pin_data,
            forbidden_terms=forbidden_terms,
            secret_patterns=patterns,
        )
        if pin_errors:
            pin_fail_payload: dict[str, Any] = {
                "schema_version": 1,
                "mode": "public-upstream-drift",
                "ok": False,
                "errors": [_SAFE_PIN_SCAN_ERROR] if _SAFE_PIN_SCAN_ERROR in pin_errors else pin_errors,
                "files_modified": [],
            }
            if _SAFE_PIN_SCAN_ERROR in pin_errors:
                pin_fail_payload["public_clean"] = False
            return pin_fail_payload
        pinned_commit = str(pin_data["workflow_commit"])

    try:
        wf_root = _resolve_workflow_root(base_root, root_overrides=root_overrides)
    except (KeyError, OSError, ValueError):
        return {
            "schema_version": 1,
            "mode": "public-upstream-drift",
            "ok": False,
            "errors": ["Unable to resolve @workflow root for upstream drift check."],
            "files_modified": [],
        }

    upstream_head_commit = _resolve_git_head_commit(wf_root)
    if upstream_head_commit is None:
        return {
            "schema_version": 1,
            "mode": "public-upstream-drift",
            "ok": False,
            "errors": ["Unable to resolve @workflow HEAD commit; repository is unavailable or invalid."],
            "files_modified": [],
        }

    head_samples, _head_prov, extract_errors = _extract_public_samples_strict_head(
        base_root=base_root,
        workflow_root=wf_root,
        upstream_head_commit=upstream_head_commit,
    )
    if extract_errors:
        return {
            "schema_version": 1,
            "mode": "public-upstream-drift",
            "ok": False,
            "errors": [_redact_local_paths(err, extra_paths=(base_root, target_dir, wf_root)) for err in extract_errors],
            "files_modified": [],
        }

    head_leakage = check_all_leakage(head_samples)
    head_rows_by_split: dict[str, list[dict[str, Any]]] = {
        split_key: [row for row in head_samples if row.get("split") == split_name]
        for split_key, _filename, split_name in _DRIFT_SPLIT_SPECS
    }

    report = compute_upstream_drift_report(
        disk_rows_by_split=disk_rows_by_split,
        head_rows_by_split=head_rows_by_split,
        pinned_workflow_commit=pinned_commit,
        upstream_head_commit=upstream_head_commit,
        leakage_ok=bool(head_leakage["ok"]),
        public_clean=True,
    )
    serialized = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    is_clean = (not _contains_local_path(serialized)) and wf_01.is_public_clean(
        serialized,
        forbidden_terms=forbidden_terms,
        secret_patterns=patterns,
    )
    if not is_clean:
        return _unsafe_drift_report_summary()

    if validated_review_path is not None and review_display_path is not None:
        report["review_out"] = review_display_path
        serialized = json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        if _contains_local_path(serialized) or not wf_01.is_public_clean(
            serialized,
            forbidden_terms=forbidden_terms,
            secret_patterns=patterns,
        ):
            return _unsafe_drift_report_summary()
        # Re-check symlinks immediately before writing under .scratch/.
        validated_review_path, review_display_path, recheck_errors = validate_review_out_path(
            review_out or review_display_path,
            repo_root=base_root,
        )
        if recheck_errors or validated_review_path is None:
            return {
                "schema_version": 1,
                "mode": "public-upstream-drift",
                "ok": False,
                "error_kind": "invalid_arg",
                "errors": recheck_errors or ["Invalid --review-out path."],
                "files_modified": [],
            }
        validated_review_path.parent.mkdir(parents=True, exist_ok=True)
        validated_review_path.write_text(serialized, encoding="utf-8")

    return report


def check_public_dataset(
    *,
    repo_root: Path | None = None,
    out_dir: Path | None = None,
    root_overrides: Mapping[str, Path] | None = None,
    force_synthetic: bool = False,
    source_pin_path: Path | None = None,
) -> dict[str, Any]:
    """Verify existing public dataset directory without overwriting any files."""
    base_root = registry.find_repo_root() if repo_root is None else Path(repo_root).resolve()
    target_dir = (base_root / "data" / "public").resolve() if out_dir is None else Path(out_dir).resolve()

    required_jsonl = [f"{nid}.jsonl" for nid in PUBLIC_WF_IDS] + ["all.jsonl", "train.jsonl", "val.jsonl"]
    required_files = required_jsonl + ["manifest.json", "README.md"]

    errors: list[str] = []
    for name in required_files:
        if not (target_dir / name).is_file():
            errors.append(f"Missing required public dataset artifact: {name}")
    display_out_dir = _display_public_dir(target_dir, base_root=base_root)
    if errors:
        return {"ok": False, "mode": "public", "out_dir": display_out_dir, "errors": errors}

    try:
        disk_manifest = json.loads((target_dir / "manifest.json").read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return {
            "ok": False,
            "mode": "public",
            "out_dir": display_out_dir,
            "errors": [f"Invalid manifest.json: {exc.msg} (line {exc.lineno}, col {exc.colno})."],
        }
    except (OSError, UnicodeDecodeError):
        return {
            "ok": False,
            "mode": "public",
            "out_dir": display_out_dir,
            "errors": ["Unable to read manifest.json."],
        }

    if disk_manifest.get("mode") != "public" or disk_manifest.get("synthetic_or_sanitized") is not True:
        errors.append("manifest.json must declare mode='public' and synthetic_or_sanitized=true.")
    if disk_manifest.get("nodes") != list(PUBLIC_WF_IDS):
        errors.append(f"manifest.json nodes mismatch: {disk_manifest.get('nodes')!r}")

    l1_nodes_by_id = _load_public_wf_nodes(base_root)
    patterns = secrets.load_patterns(base_root / "config" / "secret_patterns.txt")
    forbidden_terms = wf_01.load_public_forbidden_terms(base_root)

    disk_rows_by_file: dict[str, list[dict[str, Any]]] = {}
    manifest_files = disk_manifest.get("files", {})
    for name in required_jsonl:
        fpath = target_dir / name
        try:
            raw_text = fpath.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            errors.append(f"{name}: unable to read JSONL file.")
            continue
        if not wf_01.is_public_clean(raw_text, forbidden_terms=forbidden_terms, secret_patterns=patterns):
            errors.append(f"{name}: failed public boundary / secret scan.")
        try:
            rows = _parse_jsonl(fpath)
        except json.JSONDecodeError as exc:
            errors.append(f"{name}: invalid JSONL ({exc.msg}; line {exc.lineno}, col {exc.colno})")
            continue
        except ValueError as exc:
            errors.append(
                f"{name}: invalid JSONL ({_redact_local_paths(str(exc), extra_paths=(base_root, target_dir))})"
            )
            continue
        except (OSError, UnicodeDecodeError):
            errors.append(f"{name}: unable to read JSONL file.")
            continue
        disk_rows_by_file[name] = rows
        expected_meta = manifest_files.get(name, {})
        actual_sha = sha256_file(fpath)
        if expected_meta.get("count") != len(rows):
            errors.append(f"{name}: manifest count {expected_meta.get('count')!r} != actual {len(rows)}")
        if expected_meta.get("sha256") != actual_sha:
            errors.append(f"{name}: manifest sha256 mismatch.")

    for doc_name in ("README.md", "manifest.json"):
        doc_path = target_dir / doc_name
        try:
            doc_text = doc_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            errors.append(f"{doc_name}: unable to read file.")
            continue
        if not wf_01.is_public_clean(doc_text, forbidden_terms=forbidden_terms, secret_patterns=patterns):
            errors.append(f"{doc_name}: failed public boundary / secret scan.")
    readme_meta = disk_manifest.get("readme", {})
    if readme_meta.get("sha256") != sha256_file(target_dir / "README.md"):
        errors.append("README.md: manifest readme sha256 mismatch.")

    if errors:
        return {"ok": False, "mode": "public", "out_dir": display_out_dir, "errors": errors}

    # Check node restrictions, golden concatenation, schema, and zero ID/data leakage.
    per_node_concat: list[dict[str, Any]] = []
    for nid in PUBLIC_WF_IDS:
        rows = disk_rows_by_file[f"{nid}.jsonl"]
        for row in rows:
            if row.get("node_id") != nid or row.get("split") != "golden":
                errors.append(f"{nid}.jsonl: unexpected node_id/split in {row.get('sample_id')!r}")
        per_node_concat.extend(rows)

    if per_node_concat != disk_rows_by_file["all.jsonl"]:
        errors.append("all.jsonl does not match concatenation of WF-*.jsonl files.")

    all_ids = {str(r.get("sample_id")) for r in disk_rows_by_file["all.jsonl"]}
    train_ids = {str(r.get("sample_id")) for r in disk_rows_by_file["train.jsonl"]}
    val_ids = {str(r.get("sample_id")) for r in disk_rows_by_file["val.jsonl"]}
    if all_ids & train_ids or all_ids & val_ids or train_ids & val_ids:
        errors.append("Split sample_id overlap detected across all.jsonl / train.jsonl / val.jsonl.")

    combined = disk_rows_by_file["all.jsonl"] + disk_rows_by_file["train.jsonl"] + disk_rows_by_file["val.jsonl"]
    for row in combined:
        if row.get("node_id") not in PUBLIC_WF_IDS:
            errors.append(f"Forbidden non-WF node {row.get('node_id')!r} in public dataset.")
        if row.get("tier") != "L1":
            errors.append(f"{row.get('sample_id')!r}: tier must be 'L1'.")
        if row.get("provenance") not in ("sanitized", "synthetic"):
            errors.append(f"{row.get('sample_id')!r}: provenance must be 'sanitized' or 'synthetic'.")
        if not _is_sample_public_valid(
            row,
            l1_nodes_by_id=l1_nodes_by_id,
            forbidden_terms=forbidden_terms,
            secret_patterns=patterns,
        ):
            errors.append(f"{row.get('sample_id')!r}: failed sample schema or public boundary validation.")

    leakage = check_all_leakage(combined)
    if not leakage["ok"]:
        errors.append("Public dataset failed cross-split leakage check.")

    # Verify deterministic rebuild consistency:
    # - sanitized mode (default C2 contract) MUST reproduce byte-for-byte from source_pin.json + pinned git commit (fail-closed).
    # - synthetic mode or explicit --synthetic retains deterministic synthetic rebuild verification.
    disk_mode = disk_manifest.get("provenance_mode")
    if force_synthetic or disk_mode == "synthetic":
        fresh_samples, fresh_prov = _extract_public_samples(
            base_root=base_root,
            root_overrides=root_overrides,
            force_synthetic=True,
        )
        fresh_texts, _ = _compute_public_artifacts(fresh_samples, fresh_prov)
        errors.extend(
            _compare_artifacts_byte_for_byte(
                target_dir,
                fresh_texts,
                rebuild_label="deterministic --public",
            )
        )
    elif disk_mode == "sanitized":
        pin_path = (
            Path(source_pin_path).expanduser().resolve()
            if source_pin_path is not None
            else (target_dir / SOURCE_PIN_FILENAME)
        )
        if not pin_path.is_file():
            errors.append(f"Missing required source pin file: {SOURCE_PIN_FILENAME}")
        else:
            pin_raw: str | None = None
            pin_data: Any = _UNSET
            try:
                pin_raw = pin_path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                errors.append(f"Unable to read {SOURCE_PIN_FILENAME}.")
            if pin_raw is not None:
                if not _is_output_public_clean(
                    pin_raw,
                    forbidden_terms=forbidden_terms,
                    secret_patterns=patterns,
                ):
                    return {
                        "ok": False,
                        "mode": "public",
                        "out_dir": display_out_dir,
                        "public_clean": False,
                        "errors": [_SAFE_PIN_SCAN_ERROR],
                    }
                try:
                    pin_data = json.loads(pin_raw)
                except json.JSONDecodeError as exc:
                    errors.append(
                        f"Invalid {SOURCE_PIN_FILENAME}: {exc.msg} (line {exc.lineno}, col {exc.colno})."
                    )

            if pin_data is not _UNSET:
                disk_source_hashes, disk_hash_errors = _collect_disk_source_hashes(disk_rows_by_file)
                errors.extend(disk_hash_errors)
                pin_errors = validate_source_pin(
                    pin_data,
                    required_source_refs=sorted(disk_source_hashes),
                    forbidden_terms=forbidden_terms,
                    secret_patterns=patterns,
                )
                if _SAFE_PIN_SCAN_ERROR in pin_errors:
                    return {
                        "ok": False,
                        "mode": "public",
                        "out_dir": display_out_dir,
                        "public_clean": False,
                        "errors": [_SAFE_PIN_SCAN_ERROR],
                    }
                errors.extend(pin_errors)
                if not pin_errors and not disk_hash_errors:
                    try:
                        workflow_root = _resolve_workflow_root(base_root, root_overrides=root_overrides)
                    except (KeyError, OSError, ValueError):
                        errors.append("Unable to resolve @workflow root for pinned source verification.")
                    else:
                        pinned_samples, pinned_prov, pinned_errors = _extract_public_samples_from_pinned_commit(
                            base_root=base_root,
                            workflow_root=workflow_root,
                            workflow_commit=str(pin_data["workflow_commit"]),
                            pin_sources=pin_data["sources"],
                            l1_nodes_by_id=l1_nodes_by_id,
                            forbidden_terms=forbidden_terms,
                            secret_patterns=patterns,
                            disk_source_hashes=disk_source_hashes,
                        )
                        errors.extend(pinned_errors)
                        if not pinned_errors:
                            fresh_texts, _ = _compute_public_artifacts(pinned_samples, pinned_prov)
                            errors.extend(
                                _compare_artifacts_byte_for_byte(
                                    target_dir,
                                    fresh_texts,
                                    rebuild_label=f"pinned-commit ({str(pin_data['workflow_commit'])[:12]})",
                                )
                            )
    else:
        errors.append(f"Unsupported or unpinned provenance_mode: {disk_mode!r}")

    return {
        "ok": len(errors) == 0,
        "mode": "public",
        "out_dir": display_out_dir,
        "errors": [_redact_local_paths(err, extra_paths=(base_root, target_dir)) for err in errors],
        "manifest": disk_manifest,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="build_dataset.py",
        description=(
            "Extract and validate the L1 node golden/train/val datasets or public WF-* dataset "
            "from read-only sources with deterministic sanitization and synthetic fallback."
        ),
    )
    parser.add_argument(
        "--public",
        action="store_true",
        help="Build or check only the public-safe WF-* dataset in data/public/ (or --out-dir).",
    )
    parser.add_argument(
        "--out-dir",
        default=None,
        help="Optional output directory override for --public mode (defaults to <output-root>/data/public).",
    )
    parser.add_argument(
        "--synthetic",
        action="store_true",
        help="Force deterministic synthetic public corpus in --public mode even when external workflow sources exist.",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify existing dataset artifacts without overwriting (pinned-source reproducibility in sanitized --public mode).",
    )
    parser.add_argument(
        "--source-pin",
        default=None,
        help="Optional explicit path to source_pin.json for --public --check / --check-upstream-drift.",
    )
    parser.add_argument(
        "--check-upstream-drift",
        action="store_true",
        help="Read-only comparison of public dataset against current @workflow HEAD; never modifies data/public/*.",
    )
    parser.add_argument(
        "--review-out",
        default=None,
        help="Optional review JSON output path (strictly inside <repo_root>/.scratch/) for --public --check-upstream-drift.",
    )
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Disable incremental cache and recompute all nodes from read-only sources.",
    )
    parser.add_argument(
        "--output-root",
        default=None,
        help="Optional output directory root (defaults to active private overlay dir in private mode, otherwise repository root).",
    )
    parser.add_argument(
        "--cache-path",
        default=None,
        help="Optional incremental cache JSON path (defaults to <output-root>/.scratch/dataset_cache.json).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        dest="as_json",
        help="Emit machine-readable JSON summary.",
    )
    return parser


def _handle_public_mode(
    args: argparse.Namespace,
    out_root: Path,
) -> int:
    public_out_dir = (
        Path(args.out_dir).expanduser().resolve()
        if args.out_dir
        else (out_root / "data" / "public")
    )
    pin_path = Path(args.source_pin).expanduser().resolve() if args.source_pin else None

    redact_paths = (_REPO_ROOT, public_out_dir, pin_path)
    gate_patterns = secrets.load_patterns(_REPO_ROOT / "config" / "secret_patterns.txt")
    gate_forbidden_terms = wf_01.load_public_forbidden_terms(_REPO_ROOT)

    if args.check_upstream_drift:
        if args.check:
            print("[ERROR] --check-upstream-drift cannot be combined with --check.", file=sys.stderr)
            return 2
        if args.synthetic:
            print("[ERROR] --check-upstream-drift cannot be combined with --synthetic.", file=sys.stderr)
            return 2
        result = _redact_result(
            check_public_upstream_drift(
                repo_root=_REPO_ROOT,
                out_dir=public_out_dir,
                source_pin_path=pin_path,
                review_out=args.review_out,
            ),
            extra_paths=redact_paths,
        )
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        if not args.as_json:
            if result.get("errors"):
                for err in result["errors"]:
                    stderr_lines.append(f"[FAIL] {err}")
                stderr_lines.append(
                    f"[ERROR] Upstream drift check failed with {len(result['errors'])} error(s)."
                )
            elif not result["drift_detected"]:
                stdout_lines.append(
                    "[OK] Upstream drift check passed: 0 differences across all/train/val "
                    f"(head={result.get('upstream_head_commit')})."
                )
            else:
                stdout_lines.append(
                    "[DRIFT] Upstream @workflow HEAD differs from on-disk public dataset "
                    "(no data/public/* files were modified; human review required):"
                )
                for split_key in ("all", "train", "val"):
                    s = result["splits"][split_key]
                    stdout_lines.append(
                        f"  - {s['file']}: content={s['content_diff_count']}, "
                        f"state={s['state_diff_count']}, source_sha256={s['source_sha256_diff_count']}, "
                        f"expected_label={s['expected_label_diff_count']}, "
                        f"only_disk={len(s['only_in_disk'])}, only_head={len(s['only_in_head'])}"
                    )
                    for ch in s["label_changes"]:
                        stdout_lines.append(
                            f"    * {ch['sample_id']} ({ch['node_id']} {ch['source_ref']}): "
                            f"{ch['disk_expected_label']} -> {ch['head_expected_label']}"
                        )
                if result.get("review_out"):
                    stdout_lines.append(f"  review_out={result['review_out']}")
        if not _emit_gated_public_output(
            result=result,
            mode="public-upstream-drift",
            as_json=args.as_json,
            stdout_lines=stdout_lines,
            stderr_lines=stderr_lines,
            forbidden_terms=gate_forbidden_terms,
            secret_patterns=gate_patterns,
        ):
            return 1
        if result.get("error_kind") == "invalid_arg":
            return 2
        return 0 if result.get("ok") is True else 1

    if args.review_out:
        print("[ERROR] --review-out requires --public --check-upstream-drift.", file=sys.stderr)
        return 2

    if args.check:
        result = _redact_result(
            check_public_dataset(
                repo_root=_REPO_ROOT,
                out_dir=public_out_dir,
                force_synthetic=args.synthetic,
                source_pin_path=pin_path,
            ),
            extra_paths=redact_paths,
        )
        stdout_lines = []
        stderr_lines = []
        if not args.as_json:
            if result["ok"]:
                totals = result["manifest"]["totals"]
                stdout_lines.append(
                    "[OK] Public dataset check passed: "
                    f"5 WF-* L1 nodes, provenance={result['manifest']['provenance_mode']}, "
                    f"golden={totals['golden']}, train={totals['train']}, val={totals['val']}."
                )
            else:
                for err in result.get("errors", []):
                    stderr_lines.append(f"[FAIL] {err}")
                stderr_lines.append(
                    f"[ERROR] Public dataset check failed with {len(result.get('errors', []))} error(s)."
                )
        if not _emit_gated_public_output(
            result=result,
            mode="public",
            as_json=args.as_json,
            stdout_lines=stdout_lines,
            stderr_lines=stderr_lines,
            forbidden_terms=gate_forbidden_terms,
            secret_patterns=gate_patterns,
        ):
            return 1
        return 0 if result["ok"] else 1

    result = build_public_dataset(
        repo_root=_REPO_ROOT,
        out_dir=public_out_dir,
        force_synthetic=args.synthetic,
    )
    manifest = result["manifest"]
    totals = manifest["totals"]
    if args.as_json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(
            "[OK] Public dataset built: "
            f"5 WF-* L1 nodes, out_dir={public_out_dir}, "
            f"provenance={manifest['provenance_mode']}, "
            f"golden={totals['golden']}, train={totals['train']}, val={totals['val']}."
        )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    explicit_out_root = Path(args.output_root).expanduser().resolve() if args.output_root else None
    cache_path = Path(args.cache_path).expanduser().resolve() if args.cache_path else None

    try:
        if args.public:
            public_out_root = explicit_out_root if explicit_out_root is not None else _REPO_ROOT
            return _handle_public_mode(args, public_out_root)
        if args.check_upstream_drift or args.review_out:
            print("[ERROR] --check-upstream-drift and --review-out require --public.", file=sys.stderr)
            return 2

        if args.check:
            result = check_dataset(repo_root=_REPO_ROOT, output_root=explicit_out_root)
            if args.as_json:
                print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
            elif result["ok"]:
                totals = result["report"]["totals"]
                leak = result["report"]["leakage"]
                print(
                    "[OK] Dataset check passed: "
                    f"11 L1 nodes, total={totals['all']} "
                    f"(golden={totals['golden']}, train={totals['train']}, val={totals['val']}), "
                    f"hash_overlaps={leak['source_sha256']['global_overlap_count']}, "
                    f"group_overlaps={leak['scenario_group_id']['global_overlap_count']}, "
                    f"near_dups={leak['near_duplicate']['near_duplicate_count']}, "
                    f"core_dups={leak['decision_core']['near_duplicate_count']}."
                )
            else:
                for err in result.get("errors", []):
                    print(f"[FAIL] {err}", file=sys.stderr)
                print(
                    f"[ERROR] Dataset check failed with {len(result.get('errors', []))} error(s).",
                    file=sys.stderr,
                )
            return 0 if result["ok"] else 1

        result = build_dataset(
            repo_root=_REPO_ROOT,
            output_root=explicit_out_root,
            cache_path=cache_path,
            use_cache=not args.no_cache,
        )
    except (FileNotFoundError, KeyError, ValueError, RuntimeError, OSError) as exc:
        if args.public:
            msg = _redact_local_paths(str(exc), extra_paths=(_REPO_ROOT, explicit_out_root))
            try:
                gate_patterns = secrets.load_patterns(_REPO_ROOT / "config" / "secret_patterns.txt")
                gate_terms = wf_01.load_public_forbidden_terms(_REPO_ROOT)
                if not _is_output_public_clean(
                    msg,
                    forbidden_terms=gate_terms,
                    secret_patterns=gate_patterns,
                ):
                    msg = _SAFE_OUTPUT_BLOCKED_ERROR
            except Exception:
                msg = _SAFE_OUTPUT_BLOCKED_ERROR
        else:
            msg = str(exc)
        print(f"[ERROR] {msg}", file=sys.stderr)
        return 1

    report = result["report"]
    totals = report["totals"]
    cache_status = result["cache_status"]
    cached_n = sum(1 for v in cache_status.values() if v == "cached")
    recomputed_n = sum(1 for v in cache_status.values() if v == "recomputed")

    if args.as_json:
        print(
            json.dumps(
                {
                    "ok": result["ok"],
                    "cache_status": cache_status,
                    "totals": totals,
                    "leakage": report["leakage"],
                    "coverage": report["coverage"],
                },
                ensure_ascii=False,
                indent=2,
                sort_keys=True,
            )
        )
    else:
        print(
            "[OK] Dataset built: "
            f"11 L1 nodes, total={totals['all']} "
            f"(golden={totals['golden']}, train={totals['train']}, val={totals['val']}), "
            f"recomputed={recomputed_n}, cached={cached_n}, "
            f"hash_overlaps={report['leakage']['source_sha256']['global_overlap_count']}, "
            f"group_overlaps={report['leakage']['scenario_group_id']['global_overlap_count']}, "
            f"near_dups={report['leakage']['near_duplicate']['near_duplicate_count']}, "
            f"core_dups={report['leakage']['decision_core']['near_duplicate_count']}."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
