"""LLM 橋接（T15 擁有，PLAN 4.3、4.4）。

路徑 B：``export_bundle`` → 在 Claude Code 分析 → ``import_result``。
路徑 C：``run_task``（需要 ``pip install 'smartcut[llm]'``，Settings.llm.api_enabled=true）。
本套件在沒有安裝 ``anthropic`` 時也必須能 import；只有 ``client.run_task`` 會延遲載入 SDK。
"""
