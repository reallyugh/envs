# baseline-oracle

**baseline: oracle**

Split `all`, 1 rep(s) per task, 8 tasks. Estimated spend $0.0000.

| scored | mean score | pass rate | refused | truncated | unresolved errors |
|---|---|---|---|---|---|
| 8 | 100.0 | 1.0 | 0 | 0 | 0 |

## By split

| | n | mean | pass rate |
|---|---|---|---|
| dev | 4 | 100.0 | 1.0 |
| test | 4 | 100.0 | 1.0 |

## By family

| | n | mean | pass rate |
|---|---|---|---|
| swe | 8 | 100.0 | 1.0 |

## Attempts

| task | split | rep | status | score | steps | $ | trace |
|---|---|---|---|---|---|---|---|
| swe/repo_cli.log-window | dev | 0 | ok | 100.0 | 2 | 0.0000 | [json](traces/swe__repo_cli.log-window__rep0.json) |
| swe/repo_codec.canonical-json | test | 0 | ok | 100.0 | 2 | 0.0000 | [json](traces/swe__repo_codec.canonical-json__rep0.json) |
| swe/repo_duration.parse-durations | dev | 0 | ok | 100.0 | 2 | 0.0000 | [json](traces/swe__repo_duration.parse-durations__rep0.json) |
| swe/repo_envsubst.default-expansion | test | 0 | ok | 100.0 | 2 | 0.0000 | [json](traces/swe__repo_envsubst.default-expansion__rep0.json) |
| swe/repo_fs.atomic-journal | dev | 0 | ok | 100.0 | 2 | 0.0000 | [json](traces/swe__repo_fs.atomic-journal__rep0.json) |
| swe/repo_retry.backoff-policy | test | 0 | ok | 100.0 | 2 | 0.0000 | [json](traces/swe__repo_retry.backoff-policy__rep0.json) |
| swe/repo_semver.prerelease-order | dev | 0 | ok | 100.0 | 2 | 0.0000 | [json](traces/swe__repo_semver.prerelease-order__rep0.json) |
| swe/repo_stream.chunked-parser | test | 0 | ok | 100.0 | 2 | 0.0000 | [json](traces/swe__repo_stream.chunked-parser__rep0.json) |
