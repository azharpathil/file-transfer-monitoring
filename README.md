# File transfer monitoring

Finds late, missing and failed files before someone asks for them, and explains each problem with a next step.

Every file goes through three stages: **fetch** (source to S3), **process**, and **push** (S3 to the destination). The monitor reads S3 and the logs in Elastic, and compares them with the list of expected files. Rules decide each status. A local AI model (Ollama) only explains the problems, so no data leaves your network.

```mermaid
flowchart LR
  T[Test tool :8083] -- test files --> S3[(S3)]
  T -- logs --> E[(Elastic)]
  S3 -- read only --> M[Monitor :8082]
  E -- read only --> M
  M <-- short facts, explanations --> O[Ollama]
  M --> P[Status page and alerts]
```

| Folder | What it is |
|---|---|
| [File Transfer monitor](File%20Transfer%20monitor) | The monitor and its page. Its Docker setup also starts S3, Elastic and, if you want, Kibana |
| [File Transfer test tool](File%20Transfer%20test%20tool) | Plays seven data sources in real time, with live test scenarios. For test systems only |

All sources, files and owners in this repository are made up.

## Start

You need Docker with about 4 GB of free memory. For AI explanations you also need [Ollama](https://ollama.com) with the model `gpt-oss:20b`. Without it, the monitor uses its standard texts.

Run this in PowerShell, in the folder of this file. On Linux or macOS use `cp` instead of `Copy-Item`.

```powershell
Copy-Item "File Transfer monitor/.env.example" "File Transfer monitor/.env"
docker compose -f "File Transfer monitor/docker-compose.yml" up -d
docker compose -f "File Transfer test tool/docker-compose.yml" up -d
```

The test tool then writes the test files of today and the logs of the last 28 days. When http://localhost:8083 shows its buttons, let the monitor learn the traffic:

```powershell
docker compose -f "File Transfer monitor/docker-compose.yml" up -d --force-recreate monitor
```

| Page | Address |
|---|---|
| Monitor | http://localhost:8082 |
| Test tool | http://localhost:8083 |
| Files on the S3 server | http://localhost:8889/buckets/demo-files/ |

## Try it

1. Open the monitor. It should say that there are no problems.
2. In the test tool, press **Easy**. The Card payments source stops sending files.
3. Wait for the countdown. After 1 to 3 minutes the monitor shows the missing file with a cause and a next step, and the test tool says **Found**.
4. Press **Normal day** to repair everything.

## Tests

Python 3.13:

```powershell
pip install boto3 moto
cd "File Transfer monitor"
python -m unittest discover -s tests
cd "../File Transfer test tool"
python -m unittest discover -s tests
```
