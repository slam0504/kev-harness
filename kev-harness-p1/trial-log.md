# Trial Log: kev-harness-p1

- **2026-12-13 | 整合者 | teamwork-workflow `pre-audit.sh --verify-cmd`**：`pre-audit.sh` 複製 worktree 至暫存沙盒時連帶納入 gitignored `.venv/`，導致 `.venv/bin/python -> /opt/homebrew/opt/python@3.13/bin/python3.13` 被判為符號連結逃逸而跳過 `--verify-cmd`。處理方式：以 `pre-audit.sh`（不帶 `--verify-cmd`）執行檔案邊界／diff／約束檢查，同時在 worktree 直接執行完整驗收指令並附上實測輸出給獨立 Auditor 核對。
