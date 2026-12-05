# Eval runs

Means are over scored attempts (0–100). Test is held out; dev is what prompts were tuned on.

| run | policy / model | effort | scored | errors | mean | test mean | dev mean | swe |
|---|---|---|---|---|---|---|---|---|
| [baseline-null](baseline-null/RUN.md) | baseline: null | – | 8 | 0 | 0.0 | 0.0 | 0.0 | 0.0 |
| [baseline-oracle](baseline-oracle/RUN.md) | baseline: oracle | – | 8 | 0 | 100.0 | 100.0 | 100.0 | 100.0 |
| [deepseek-v4.1-flash-1017-medium](deepseek-v4.1-flash-1017-medium/RUN.md) | openai-compatible:deepseek/deepseek-v4.1-flash-1017 | medium | 24 | 0 | 83.3 | 83.3 | 83.3 | 83.3 |
| [qwen3.5-9b](qwen3.5-9b/RUN.md) | openai-compatible:qwen/qwen3.5-9b | – | 24 | 0 | 45.8 | 41.7 | 50.0 | 45.8 |
