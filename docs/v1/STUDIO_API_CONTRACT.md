# PM-DOS Studio V1 API contract (parent-owned server + subagent 19 frontend)

Base URL: `http://127.0.0.1:8765` (default). All JSON UTF-8, camelCase not required; responses use snake_case.

## Read-only / page bootstrap

- `GET /api/health` → `{ok, version, hardware, time}`
- `GET /api/bootstrap` → `{project, environment, cores, datasets, literature, benchmarks, existing, job_counts}`
- `GET /api/environment` → environment.scan_environment()
- `GET /api/project` → current project JSON; `POST /api/project` body project JSON → `{ok, project, validation}`
- `GET /api/cores?q=&material=` → core library rows + material list
- `GET /api/literature?q=` → local literature/benchmark catalog
- `GET /api/benchmarks` → Shindo + 6 kW benchmark facts and limitations
- `GET /api/existing` → existing real solver evidence (FEMM/Maxwell/PLECS) imported read-only
- `GET /api/datasets` → database/model summary
- `GET /api/geometry/preview.svg` → generated SVG (content-type image/svg+xml)
- `GET /api/geometry/preview.png` → PNG if generated, else SVG fallback URL in JSON

## Design calculations (synchronous, fast L0/L1)

- `POST /api/design/theory` body `{project}` → `{ok, result, records, warnings}`
- `POST /api/design/winding` body `{project}` → `{ok, winding, layers, connections, mmf, checks, warnings}`
- `POST /api/design/geometry` body `{project}` → `{ok, geometry, files, previews, checks, warnings}`
- `POST /api/design/vias` body `{project, options?}` → `{ok, candidates, selected, checks, warnings}`
- `POST /api/design/terminations` body `{project}` → `{ok, schemes, selected, checks, warnings}`
- `POST /api/design/losses` body `{project, operating?}` → `{ok, result, comparisons, warnings}`
- `POST /api/design/thermal` body `{project, operating?}` → `{ok, result, iterations, warnings}`
- `POST /api/design/all` body `{project}` → combined deterministic design result

## Background jobs (persistent, pause/resume/cancel)

- `POST /api/jobs` body `{kind, params}` → `{ok, job}`; kinds: `workflow`, `optimize`, `femm_sweep`, `maxwell_case`, `plecs_window`, `report`, `validate`
- `GET /api/jobs` → `{jobs:[...]}`
- `GET /api/jobs/{id}` → `{job, logs:[...]}`
- `POST /api/jobs/{id}/pause` → job
- `POST /api/jobs/{id}/resume` → job
- `POST /api/jobs/{id}/cancel` → job
- `GET /api/jobs/{id}/logs?after=0` → `{lines:[...], next: n}`

## Optimization / data / export

- `POST /api/optimize` body `{project, options?}` → `{ok, candidates, pareto, history, files, warnings}` (may run as job if long)
- `GET /api/models` → trained models / evaluation summary
- `POST /api/models/train` body `{dataset?, algorithm?}` → job or result (no leakage)
- `POST /api/export/report` body `{project?}` → `{ok, files:{md, html, docx?, pdf?, xlsx?, csv?}, warnings}`
- `POST /api/export/kicad` body `{project?}` → `{ok, kicad_pcb, drc, files, warnings, not_for_fabrication:true}`
- `GET /api/l4/template` → low-energy measurement template summary
- `POST /api/l4/import` body `{record}` → validation result; synthetic records never become real L4

## Frontend requirements (subagent 19)

Single-page Chinese UI in `src/planarmag/studio/static/{index.html,app.js,style.css}`; no external CDN/network.
Sidebar/tabs MUST include: 项目/参数, 磁芯库, 绕组设计, PCB 几何与层叠, 过孔设计, 端接设计, 理论/损耗/热, FEMM, Maxwell, PLECS, 优化, 数据库/ML, 文献/基准, L4 实验, 报告/导出, 任务日志.
Buttons call the endpoints above with loading/error/result states, SVG/PNG previews, job status polling, pause/resume/cancel, and Pareto/chart rendering without external libraries. Unimplemented backend features must show returned status honestly (`NOT_IMPLEMENTED`/`BLOCKED`/`NOT_RELEASED`), never fake results. Every page shows **研究用途 · 硬件 NOT_RELEASED**.
