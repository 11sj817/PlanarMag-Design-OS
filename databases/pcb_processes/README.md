# PCB process database (seed / policy only)

No PCB manufacturer capability has been certified or stored as a production rule in V0.1.

The geometry rules in `src/planarmag/optimization/via_optimizer.py` (`TEACHING_GEOMETRY_RULES`) and `docs/theory/formulas.md` are **synthetic teaching assumptions** for workflow testing:
- they are not a PCB vendor DFM specification;
- they do not establish voltage clearance, creepage, dielectric withstand, partial discharge or thermal capability;
- confirm rules with the actual PCB vendor, stackup and applicable safety standard before design release.

`Knowledge entry K-LIT-CHAKKIRALA-001` records an industry presentation's example rules with limitations; it must not be applied globally as a project rule.
