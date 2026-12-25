"""Build a project-local CapCut draft from the canonical Studio revision."""
import json
import sys
from pathlib import Path

from render_preview import ARTIFACTS, command, ensure_revision, publish
from studio_model import (
    BUILDER, FPS, SR, VERSION, atomic_write, compile_timeline, configuration,
    contained, digest, project_parser, project_path, stable,
)

import subprocess


def boundary(index,rate):
    return (1_000_000*index+rate//2)//rate


def placed(path,a,b,rate,gain):
    start,duration=boundary(a,rate),boundary(b,rate)-boundary(a,rate)
    return dict(path=str(path),start=start/1e6,duration=duration/1e6,
                source_start=0,source_duration=duration/1e6,speed=1,volume=gain)


def write_spec(root,cfg,media,render):
    timeline=compile_timeline(cfg)
    revision=render["revision"]
    folder=contained(root,f"{ARTIFACTS}/{revision}")
    slug="cutpilot-"+cfg["meta"]["slug"]
    reason="Canonical fallback until native frame, geometry and mix mappings are verified in CapCut Desktop"
    picture=contained(root,render["picture"])
    sound=contained(root,render["mix"])
    spec=dict(name=slug,width=1920,height=1080,fps=FPS,tracks=[
        dict(type="video",name="Solar Drip program picture",segments=[placed(picture,0,timeline["frames"],FPS,0)]),
        dict(type="audio",name="Solar Drip PCM master",segments=[placed(sound,0,timeline["samples"],SR,1)])
    ],solarDripV3=dict(compilerVersion=VERSION,revision=revision,configDigest=digest(stable(cfg)),
        mediaDigest=digest(stable(media)),config=cfg,media=media,compiled=timeline,
        bakedRanges=[dict(kind="picture",startFrame=0,endFrame=timeline["frames"],reason=reason),
                     dict(kind="audio",startSample=0,endSample=timeline["samples"],
                          reason="Preserve sample-accurate fades, crossfades, solo precedence and master clipping")],
        representations={
            "video":[dict(id=x["id"],mode="baked",start=x["start"],end=x["end"]) for x in timeline["video"]],
            "visuals":[dict(id=x["id"],mode="baked",start=x["start"],end=x["end"]) for x in timeline["visuals"]],
            "audio":[dict(id=p["id"],mode="baked" if p["enabled"] else "silent",start=p["start"],end=p["end"])
                     for p in timeline["audio"]]
        }))
    path=folder/"capcut_timeline.json"
    raw=stable(spec)
    if not path.is_file() or path.read_bytes()!=raw:
        atomic_write(path,raw)
    return path


def export_draft(root,cfg,media,render,status=lambda stage:None):
    revision=render["revision"]
    path=write_spec(root,cfg,media,render)
    draft=contained(root,f"output/capcut/cutpilot-{cfg['meta']['slug']}-{revision[:16]}")
    folder=path.parent
    sentinel=folder/"draft.json"
    config_digest=digest(path.read_bytes())
    if sentinel.is_file() and (draft/"draft_content.json").is_file() and (draft/"timeline-spec.json").is_file():
        existing=json.loads(sentinel.read_bytes())
        if existing.get("specDigest")==config_digest:
            return existing
    if not BUILDER or not Path(BUILDER).is_file():
        raise RuntimeError(
            "CapCut draft export is optional and not configured. "
            "Set CUTPILOT_CAPCUT_BUILDER or use --spec-only."
        )
    status("CapCut local draft")
    result=command([sys.executable,BUILDER,"--spec",path,"--out",draft],root,
                   stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    if result.stdout:
        print(result.stdout.decode("utf-8","replace").rstrip(),flush=True)
    if not (draft/"draft_content.json").is_file() or not (draft/"timeline-spec.json").is_file():
        raise RuntimeError("CapCut builder did not produce a complete local draft")
    built=json.loads((draft/"timeline-spec.json").read_bytes())
    if built.get("solarDripV3",{}).get("revision")!=revision:
        raise RuntimeError("CapCut draft recorded a different render revision")
    data=dict(draft=draft.relative_to(root).as_posix(),spec=path.relative_to(root).as_posix(),specDigest=config_digest)
    atomic_write(sentinel,stable(data))
    return data


def publish_export(root,result):
    publish(root,result)
    atomic_write(contained(root,"src/capcut_timeline.json"),contained(root,result["spec"]).read_bytes())
    atomic_write(contained(root,"output/studio-v3/latest.json"),stable(result))


def main():
    parser=project_parser("Build the local Solar Drip CapCut draft")
    parser.add_argument("--config")
    parser.add_argument("--spec-only",action="store_true",help="Write the timeline spec JSON without creating a CapCut draft")
    args=parser.parse_args()
    root=project_path(args.project or args.project_path)
    cfg,media,saved=configuration(root,contained(root,args.config) if args.config else None)
    status=lambda stage:print(stage,flush=True)
    render=ensure_revision(root,cfg,media,status)
    if args.spec_only:
        print(write_spec(root,cfg,media,render))
        return
    result=dict(render,**export_draft(root,cfg,media,render,status),savedRevision=saved)
    publish_export(root,result)
    print(json.dumps(result,indent=2))


if __name__=="__main__":
    main()
