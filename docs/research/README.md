# Research notes pointer

Curated V0.1 literature distillation lives in structured form:

- `../../databases/knowledge/literature_extractions.jsonl` (10 sources)
- `../../databases/knowledge/engineering_knowledge.jsonl` (14 entries with limitations/status)
- `../../artifacts/literature/reproduction_xie2026.md` (reproduced case with source inconsistency noted)
- `../../artifacts/literature/catalog_summary.json` (104 Zotero records, 99 PDFs, topic classification)
- `../../artifacts/literature/openalex_doi_checks.json` and `openalex_search_results.jsonl`

Key research conclusions already reflected in code/docs:
1. Dowell is a 1-D foil screening model; it cannot quantify termination/via/3-D losses.
2. 2-D/3-D FEA differences become material at MHz-range PCB winding loss (Taylor 2017).
3. Modular Layer Model (Chen 2016) and impedance-matrix connection method (Xie 2026) motivate separating fixed geometry impedance extraction from connection optimization.
4. Via thermal optima (Shen 2020) are not electrical AC-resistance optima; they must be separate objectives.
5. Manufacturer design-rule slides and single-paper observations are context-bound; confirm with actual vendor/standard and record evidence status.
