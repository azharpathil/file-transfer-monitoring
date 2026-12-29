# File transfer test tool

DEV ONLY. Makes the test files and logs for the file transfer monitor, which is a separate app. This tool writes to the test S3 and Elastic. The monitor only reads them, so it finds each problem by itself.

## Start

1. In the folder `File Transfer monitor`: `docker compose up -d`
2. In this folder: `docker compose up -d`
3. Open http://localhost:8083. The files are at http://localhost:8889/buckets/demo-files/. The first start takes a few minutes, because it writes today's files and the logs of the last 28 days.

Both folders must be next to each other. This tool reads the made-up S3 keys from the monitor's `.env`.

## Live scenarios

Files arrive by themselves all day, at the normal times of each source. A scenario starts now and changes only the files that arrive from now on, like a real problem. The monitor is not told about it. The page shows when the monitor found it, and how long that took.

**Stop all new files** stops every source. **Start all again** lets new files arrive on time. The missed files stay missing until you press **Send the missed files now**, and then they are late.

You can also choose a problem for one source:

| Choice | In S3 | In Elastic | The monitor shows |
|---|---|---|---|
| Stop new files | Nothing new | "No such file" errors | Missing |
| Stop the fetch job | Nothing new | No log lines for these files | Missing |
| Files come late | Each file about 3 minutes late | "No such file" errors until it comes | Missing, then Late |
| Files come empty | Files of 0 bytes | Normal fetch logs | Failed |
| Login refused | Nothing new | "Permission denied" errors | Failed |
| Processing fails | No processed file | An error of the processor | Failed |
| Delivery fails | All files | An error of the delivery | Failed |

| Ready-made | What happens from now on |
|---|---|
| Normal day | Ends every scenario and repairs all changed files |
| Easy | Card payments stops sending |
| Medium | Web orders come late, Warehouse files come empty |
| Hard | Web orders refuses the login: many files, one cause |
| Busy day | Five sources, each with a different problem |

How long it takes: a file counts as missing 1 minute after its due time. So the first result comes after about 1 to 3 minutes for Card payments, Web orders and Store sales (09:00 to 23:57), up to 5 for Warehouse and up to 6 for Bank. **Files come late** takes about 2 minutes more. The countdown under the buttons shows the time that is left. Let one scenario run until it says **Found**: another scenario ends it, except for a source that has the same problem in both. Payroll and Suppliers send files only in the morning, so use **Single files** for those.

## Single files

| Button | In S3 | In Elastic | The monitor shows |
|---|---|---|---|
| Add on time | The file, at its normal time | Its normal logs | On time |
| Add late | The file, arriving now | Logs with the time of now | Late |
| Delete | The file is removed | "No such file" errors instead of its logs | Missing |
| Do not send | Nothing, for a file of later today | "No such file" errors when it should come | Missing, once it is overdue |

A file can only be late after its due time plus the allowed delay. **Add all on time** and **Add all late** repair every changed file of the chosen source.

## Good to know

- The list of expected files comes from the monitor (http://localhost:8082/expected.json). After changing the files in the monitor's `config.json`, restart the monitor, then this tool. It then makes all test data again. When it is ready, restart the monitor once more, so that it learns the new traffic.
- It writes only to the bucket `demo-files` and the index `demo-logs`. **The first start empties both.** It refuses any address that is not local.
- To start again from nothing: `docker compose down -v`, then `docker compose up -d`.
- To see its messages: `docker compose logs tool`. Tests: `python -m unittest discover -s tests`.

| File | Purpose |
|---|---|
| `app.py` | The clock, the live scenarios, the changes by hand and the web server |
| `samples.py` | What happens to a file: its copies, its logs and the list of scenarios |
| `store.py` | Writes to S3 and Elastic |
| `page.html` | The page |
