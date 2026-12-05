# qwen3.5-9b

**openai-compatible:qwen/qwen3.5-9b**, served as `qwen/qwen3.5-9b`

Split `all`, 3 rep(s) per task, 8 tasks. Estimated spend $0.6374.

| scored | mean score | pass rate | refused | truncated | unresolved errors |
|---|---|---|---|---|---|
| 24 | 45.8 | 0.5 | 0 | 0 | 0 |

## By split

| | n | mean | pass rate |
|---|---|---|---|
| dev | 12 | 50.0 | 0.5 |
| test | 12 | 41.7 | 0.417 |

## By family

| | n | mean | pass rate |
|---|---|---|---|
| swe | 24 | 45.8 | 0.458 |

## Attempts

| task | split | rep | status | score | steps | $ |
|---|---|---|---|---|---|---|
| swe/repo_cli.log-window | dev | 0 | ok | 0.0 | 22 | 0.0124 |
| swe/repo_cli.log-window | dev | 1 | ok | 0.0 | 16 | 0.0059 |
| swe/repo_cli.log-window | dev | 2 | ok | 0.0 | 38 | 0.0424 |
| swe/repo_codec.canonical-json | test | 0 | ok | 100.0 | 19 | 0.0098 |
| swe/repo_codec.canonical-json | test | 1 | ok | 100.0 | 33 | 0.0406 |
| swe/repo_codec.canonical-json | test | 2 | ok | 100.0 | 14 | 0.0061 |
| swe/repo_duration.parse-durations | dev | 0 | turn_limit | 0.0 | 40 | 0.0445 |
| swe/repo_duration.parse-durations | dev | 1 | ok | 100.0 | 40 | 0.0425 |
| swe/repo_duration.parse-durations | dev | 2 | ok | 100.0 | 20 | 0.0095 |
| swe/repo_envsubst.default-expansion | test | 0 | turn_limit | 0.0 | 40 | 0.0380 |
| swe/repo_envsubst.default-expansion | test | 1 | turn_limit | 0.0 | 40 | 0.0441 |
| swe/repo_envsubst.default-expansion | test | 2 | turn_limit | 0.0 | 40 | 0.0351 |
| swe/repo_fs.atomic-journal | dev | 0 | ok | 0.0 | 5 | 0.0014 |
| swe/repo_fs.atomic-journal | dev | 1 | ok | 100.0 | 39 | 0.0730 |
| swe/repo_fs.atomic-journal | dev | 2 | ok | 0.0 | 22 | 0.0177 |
| swe/repo_retry.backoff-policy | test | 0 | ok | 100.0 | 12 | 0.0057 |
| swe/repo_retry.backoff-policy | test | 1 | ok | 100.0 | 16 | 0.0125 |
| swe/repo_retry.backoff-policy | test | 2 | ok | 0.0 | 8 | 0.0029 |
| swe/repo_semver.prerelease-order | dev | 0 | ok | 100.0 | 15 | 0.0094 |
| swe/repo_semver.prerelease-order | dev | 1 | ok | 100.0 | 13 | 0.0074 |
| swe/repo_semver.prerelease-order | dev | 2 | ok | 100.0 | 15 | 0.0080 |
| swe/repo_stream.chunked-parser | test | 0 | turn_limit | 0.0 | 40 | 0.0510 |
| swe/repo_stream.chunked-parser | test | 1 | turn_limit | 0.0 | 40 | 0.0689 |
| swe/repo_stream.chunked-parser | test | 2 | turn_limit | 0.0 | 40 | 0.0485 |
