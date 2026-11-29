"""Helpers for the discovery script tests: load a skill script as a module, and write a SYNTHETIC Talend export.

The export is hand-written to the usual Talend .item structure (node / elementParameter / contextParameter);
it is not a real export and doesn't prove the parser handles every Talend version.
"""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / ".claude" / "skills" / "talend-migration-discovery" / "scripts"


def load_script(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _node(ctype, unique, **params):
    ps = "".join(f'\n    <elementParameter field="TEXT" name="{k}" value="{v}"/>' for k, v in params.items())
    return f'  <node componentName="{ctype}" componentVersion="0.1" posX="0" posY="0">\n    <elementParameter field="TEXT" name="UNIQUE_NAME" value="{unique}"/>{ps}\n  </node>\n'


def _item(nodes, contexts=()):
    ctx = "".join(f'    <contextParameter name="{c}" type="id_String" value="x"/>\n' for c in contexts)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<!-- SYNTHETIC test fixture - not a real Talend export -->\n'
            '<talendfile:ProcessType xmlns:talendfile="platform:/resource/org.talend.model/model/TalendFile.xsd" defaultContext="Default">\n'
            f'  <context confirmationNeeded="false" name="Default">\n{ctx}  </context>\n' + "".join(nodes) +
            '</talendfile:ProcessType>\n')


Q = "&quot;"  # Talend quotes literals: value="&quot;STG_ORDERS&quot;"

JOBS = {
    # ParentLoad runs ChildStage (tRunJob) and calls a procedure (SQL the parser can't read)
    "process/Orders/ParentLoad_0.1.item": _item([
        _node("tRunJob", "tRunJob_1", PROCESS="ChildStage"),
        _node("tSnowflakeRow", "tSnowflakeRow_1", QUERY=f"{Q}CALL SP_X(){Q}"),
    ]),
    # two versions: 0.2 wins
    "process/Orders/ChildStage_0.1.item": _item([_node("tFileInputDelimited", "tFileInputDelimited_1")]),
    "process/Orders/ChildStage_0.2.item": _item([
        _node("tFileInputDelimited", "tFileInputDelimited_1"),
        _node("tMap", "tMap_1"),
        _node("tSnowflakeOutputBulkExec", "tSnowflakeOutputBulkExec_1", TABLE=f"{Q}STG_ORDERS{Q}"),
    ], contexts=("s3_path", "stage_table")),
    # reads what ChildStage writes; tFilterRow / tAggregateRow are transforms, not SQL
    "process/Reports/ReportOrders_0.1.item": _item([
        _node("tSnowflakeInput", "tSnowflakeInput_1", TABLE=f"{Q}STG_ORDERS{Q}"),
        _node("tFilterRow", "tFilterRow_1"),
        _node("tAggregateRow", "tAggregateRow_1"),
        _node("tFileOutputDelimited", "tFileOutputDelimited_1"),
    ]),
    # independent, with Java code
    "process/Customers/Standalone_1.0.item": _item([
        _node("tFileInputDelimited", "tFileInputDelimited_1"),
        _node("tJavaRow", "tJavaRow_1"),
        _node("tSnowflakeOutputBulkExec", "tSnowflakeOutputBulkExec_1", TABLE=f"{Q}STG_CUSTOMERS{Q}"),
    ]),
}


def write_export(root: Path, jobs: dict = None) -> Path:
    for rel, text in (jobs or JOBS).items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return root
