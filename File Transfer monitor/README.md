# File transfer monitor

Finds late, missing and failed files across three stages (fetch, process, push). Rules decide each status, and a local Ollama model explains the problems. The monitor only reads S3 and Elastic. It never writes there.

The test files come from a separate app, in the folder `File Transfer test tool` next to this one.

## Start

| Task | Command |
|---|---|
| Start | `docker compose up -d` |
| Start with Kibana | `docker compose --profile kibana up -d` |
| Check that all run | `docker compose ps` |
| Use changed code or settings | `docker compose up -d --force-recreate monitor` |
| See its messages and alerts | `docker compose logs -f monitor` |
| Test the link to Ollama | `docker compose exec monitor python check_ollama.py` |
| Stop | `docker compose down` |

Then start the test tool in its own folder, also with `docker compose up -d`.

- Monitor: http://localhost:8082
- Files on the S3 server: http://localhost:8889/buckets/demo-files/ (you can look and download, but not change anything)
- Test tool: http://localhost:8083
- Kibana: http://localhost:5601, data view `demo-logs`
- Elastic: http://localhost:9200, index `demo-logs`. S3 for programs: http://localhost:8333, bucket `demo-files`

The page shows one card per data source. Click a card to see its problems, phases and files. The monitor checks every 5 seconds. When something changes, it looks twice before it shows a problem or sends an alert, because S3 and Elastic are read one after the other.

`docker compose down -v` also deletes the test files, the logs and what the monitor has learned.

## Files

| File | Purpose |
|---|---|
| `config.json` | Expected files, times, limits, S3, Elastic and the model name |
| `expected.py` | Turns that list into one entry per file and due time |
| `monitor.py` | Runs the checks and serves the page |
| `live.py` | One check: read, apply the rules, send alerts |
| `sources.py` | Read-only S3 and Elastic readers |
| `checker.py`, `groups.py` | The rules, and grouping by common cause |
| `explain.py` | Ollama explanations and the standard texts |
| `experience.py` | Learns the normal traffic of each source |
| `page.py` | Draws the status page |
| `traffic.py` | Optional: watches feeds per minute (spike, stopped, piling up, sent twice) |
| `check_ollama.py`, `two-pc/` | Ollama on another PC |
| `tests/` | Automated tests: `python -m unittest discover -s tests` |

## Expected files

Each entry in `files` is one daily file with a `due` time, or a file that comes many times a day. Those have `{time}` in the name and one of these:

- `"every_min": 10, "from": "09:00", "to": "21:45"`: one file every 10 minutes
- `"from": "10:00", "every_min": 0.5, "count": 40`: a burst of 40 files
- `"per_hour": [5, 5, ...]`: 24 numbers, one for each hour of the day

After a change, restart the monitor, then the test tool, and then the monitor again.

## Status rules

| Status | Meaning |
|---|---|
| Missing | Not in S3 after its due time plus the allowed delay |
| Failed | A login, connection, processing or push problem, or a file that is too small or incomplete |
| Late | Arrived, but a stage took longer than allowed |
| Not due yet | Not finished, but still within its time |
| Unknown | S3 or fresh logs are not available |

A failed try followed by a successful retry is not reported as a problem.

Files that share the source, stage and cause are shown as one problem when there are at least 3 (`group_at_least`). Push problems are grouped by destination.

## Alerts

One alert is sent when a problem starts or changes, and one when it is solved. Alerts go to the page, `docker compose logs monitor` and `output/alerts.log`. To send them to a chat tool, set `webhook_url` in `config.json`. It sends `{"text": "..."}`, so check that your tool accepts that format.

## Learning the traffic pattern

Nobody types the patterns in. `experience.py` learns them for each source:

1. At the first start it reads the arrivals of the last 28 days from the logs. After that, every check saves how many files arrived in each hour. It keeps 60 days.
2. After 7 days (`learn_days`) the middle value of the past days is the normal level for each hour. Working days and weekends are kept apart once there are 7 of each. One bad day does not change the result.
3. Today is compared with it: normal, quieter or busier than normal. Finished hours only.

It is statistics, not the AI model. It never changes a file's status or sends an alert.

## Connect real data

1. In `config.json`, fill in `s3` and `elastic`. Under `fields`, `stage_values` and `event_values`, put the names your logs really use.
2. Replace the sample `files` list with your own expected files, and remove `"sample": true`.
3. Remove `"arrival_from_logs": true` if the S3 upload time is the real arrival time.
4. In `docker-compose.yml`, remove `S3_URL` and `ES_URL` from the monitor. They point to the local test services.
5. Give the monitor read-only access: `s3:ListBucket` on the bucket, and an Elastic API key with only the `read` privilege on the log index.
6. Provide the keys as environment variables or an AWS profile, never in `config.json`. Elastic uses `ELASTIC_API_KEY`.

Do not run the test tool with real systems. It refuses any address that is not local.

The log index should receive at least one entry every 30 minutes. Otherwise the monitor reports the logs as out of date (`log_max_age_min`).

Limits: due times must fall within one calendar day, each file is expected once a day, and "success" at push means our job finished, not that the destination processed the file.

## Ollama on another PC

Ollama runs on the GPU PC and Docker runs on this one. Both must be on the same network. Only the short facts about each problem go to the GPU PC.

1. **Docker PC:** find its address with `(Get-NetIPConfiguration | Where-Object IPv4DefaultGateway).IPv4Address.IPAddress`.
2. **GPU PC:** copy `two-pc\1-ollama-pc.ps1` there. Open PowerShell as administrator in that folder and run
   `powershell -ExecutionPolicy Bypass -File 1-ollama-pc.ps1 -DockerPcIp <Docker PC address>`.
   It makes Ollama listen on the network and opens port 11434 for the Docker PC only. It also turns off other inbound firewall rules for ollama.exe.
3. **Docker PC:** in the project folder run
   `powershell -ExecutionPolicy Bypass -File two-pc\2-docker-pc.ps1 -OllamaPcIp <GPU PC address>`.
4. **Docker PC:** `docker compose up -d`, then `docker compose exec monitor python check_ollama.py`.

Good to know:

- Router addresses can change. Reserve a fixed address for both PCs in the router, or run both scripts again after a change.
- Turn off sleep on the GPU PC. While it is off, monitoring continues with standard explanations.
- Ollama has no login and the traffic is not encrypted, so use a trusted network and never forward port 11434 on the router.
- If the GPU PC runs Linux: `sudo systemctl edit ollama.service`, add `[Service]` and `Environment="OLLAMA_HOST=0.0.0.0:11434"`, then `sudo systemctl restart ollama`. Allow the Docker PC only, for example `sudo ufw allow from <Docker PC address> to any port 11434 proto tcp`.
- To undo on the GPU PC (administrator): `[Environment]::SetEnvironmentVariable("OLLAMA_HOST", $null, "Machine")` and `Remove-NetFirewallRule -DisplayName "Ollama for file-transfer-monitor"`, then restart Ollama. Rules the script turned off stay off.

## Open the page from a second PC

On the Docker PC, open PowerShell as administrator in the project folder and run
`powershell -ExecutionPolicy Bypass -File two-pc\3-share-page.ps1 -ViewerPcIp <second PC address>`,
then `docker compose up -d`.
Open `http://<Docker PC address>:8082` on the second PC.

Only that address can open the page; it has no login. Undo with `-Off` instead of `-ViewerPcIp`, then run the same docker command. S3, Elastic and the test tool stay closed to other PCs.
