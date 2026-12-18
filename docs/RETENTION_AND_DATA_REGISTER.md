# Retention and data register

Every place page data (or text derived from it) can persist. "Owner" is who must delete it.

| Location | Content | Owner | Retention | Delete with |
|---|---|---|---|---|
| `data/`, `synthetic_statements/` | source PDFs, ground truth | operator | per data policy; synthetic now | manual |
| `runs/_cache/**` | page-derived text/blocks (hold statement content) | operator | until purged | `bash scripts/purge_local.sh --yes` |
| `runs/<run>/`, `results/` | predictions, rows, metrics, T4 logs | operator | per run | `purge_local.sh --yes --runs` |
| `~/.ocr-session/` (laptop) | throwaway gateway key, pepper, key store, SSH key refs for the current session | operator | one session | `purge_local.sh --yes` |
| box `/dev/shm` | page image during one request | pipeline service | one request | `finally: unlink`; checked by `verify_box_t4.sh --post-launch` |
| box memory / GPU | pages, crops, text | n/a | process lifetime | instance destroy |
| box `~/audit.jsonl` | metadata only (no content) | operator | until teardown | pulled, scanned, then instance destroyed |
| box `~/*.log` | service/vLLM logs (request/output logging off; warning level) | operator | until teardown | pulled, scanned, then destroyed |
| box `~/.ocr`, `~/.vllm_key` | secrets, 0600 | operator | until teardown | instance destroy |
| vast.ai | instance, volumes, SSH key registration | operator | until destroyed | `vastai destroy instance <ID> -y`; `show instances/volumes` must be `[]`; `vastai delete ssh-key` |

Not covered: backups outside this repo, shell history, OS swap on the laptop. [NOT DONE] encryption of the
local caches (use FileVault; the register records the dependency).
