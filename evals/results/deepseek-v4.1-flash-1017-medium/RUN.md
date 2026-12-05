# deepseek-v4.1-flash-1017-medium

**openai-compatible:deepseek/deepseek-v4.1-flash-1017**, effort `medium`, served as `deepseek/deepseek-v4.1-flash-1017`

Split `all`, 3 rep(s) per task, 8 tasks. Estimated spend $0.0182.

| scored | mean score | pass rate | refused | truncated | unresolved errors |
|---|---|---|---|---|---|
| 24 | 83.3 | 0.8 | 0 | 0 | 0 |

## By split

| | n | mean | pass rate |
|---|---|---|---|
| dev | 12 | 83.3 | 0.833 |
| test | 12 | 83.3 | 0.833 |

## By family

| | n | mean | pass rate |
|---|---|---|---|
| swe | 24 | 83.3 | 0.833 |

## Attempts

| task | split | rep | status | score | steps | $ |
|---|---|---|---|---|---|---|
| swe/repo_cli.log-window | dev | 0 | ok | 0.0 | 5 | 0.0007 |
| swe/repo_cli.log-window | dev | 1 | ok | 100.0 | 5 | 0.0006 |
| swe/repo_cli.log-window | dev | 2 | ok | 0.0 | 6 | 0.0008 |
| swe/repo_codec.canonical-json | test | 0 | ok | 100.0 | 6 | 0.0007 |
| swe/repo_codec.canonical-json | test | 1 | ok | 100.0 | 5 | 0.0004 |
| swe/repo_codec.canonical-json | test | 2 | ok | 100.0 | 5 | 0.0005 |
| swe/repo_duration.parse-durations | dev | 0 | ok | 100.0 | 5 | 0.0005 |
| swe/repo_duration.parse-durations | dev | 1 | ok | 100.0 | 6 | 0.0007 |
| swe/repo_duration.parse-durations | dev | 2 | ok | 100.0 | 6 | 0.0010 |
| swe/repo_envsubst.default-expansion | test | 0 | ok | 100.0 | 6 | 0.0007 |
| swe/repo_envsubst.default-expansion | test | 1 | ok | 100.0 | 5 | 0.0006 |
| swe/repo_envsubst.default-expansion | test | 2 | ok | 100.0 | 6 | 0.0009 |
| swe/repo_fs.atomic-journal | dev | 0 | ok | 100.0 | 6 | 0.0006 |
| swe/repo_fs.atomic-journal | dev | 1 | ok | 100.0 | 5 | 0.0005 |
| swe/repo_fs.atomic-journal | dev | 2 | ok | 100.0 | 5 | 0.0005 |
| swe/repo_retry.backoff-policy | test | 0 | ok | 100.0 | 4 | 0.0006 |
| swe/repo_retry.backoff-policy | test | 1 | ok | 100.0 | 5 | 0.0005 |
| swe/repo_retry.backoff-policy | test | 2 | ok | 100.0 | 5 | 0.0007 |
| swe/repo_semver.prerelease-order | dev | 0 | ok | 100.0 | 5 | 0.0006 |
| swe/repo_semver.prerelease-order | dev | 1 | ok | 100.0 | 4 | 0.0004 |
| swe/repo_semver.prerelease-order | dev | 2 | ok | 100.0 | 6 | 0.0006 |
| swe/repo_stream.chunked-parser | test | 0 | ok | 100.0 | 16 | 0.0033 |
| swe/repo_stream.chunked-parser | test | 1 | ok | 0.0 | 5 | 0.0005 |
| swe/repo_stream.chunked-parser | test | 2 | ok | 0.0 | 5 | 0.0009 |
