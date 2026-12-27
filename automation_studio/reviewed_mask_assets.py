"""Data-only, bounded video-mask review ingress for the existing asset library.

Bundles are unreviewed transport, never training truth. Durable reviews and
assets belong to TrainingAssetLibraryStore; this module creates no store/owner.
"""
from dataclasses import dataclass
import io
import json
import re
from pathlib import Path

import numpy as np
from PIL import Image

from .asset_dataset_importer import AssetDatasetImporterError, _sha256_bytes, _sha256_value

BUNDLE_SCHEMA = "reviewable_video_masks_v0_1"
REVIEW_KEY = "video_mask_reviews"
DECISIONS = {"QUALIFIED", "NEEDS_CORRECTION", "REJECTED", "UNREVIEWED"}


def fail(code):
    raise AssetDatasetImporterError(code)


def png(image):
    buffer = io.BytesIO(); image.save(buffer, format="PNG"); return buffer.getvalue()


def candidate_fingerprint(source, producer, candidate):
    return _sha256_value({"source":source,"producer":producer,
        "candidate":{k:v for k,v in candidate.items() if k not in {"candidate_id", "status", "rgb_path", "mask_path"}}})


def bundle_hash(payload):
    return _sha256_value({k:v for k,v in payload.items() if k != "bundle_hash"})


def local_file(root, relative):
    if not isinstance(relative,str) or not relative or ":" in relative or "\\" in relative:
        fail("MASK_REVIEW_PATH_INVALID")
    path=(root/relative).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file(): fail("MASK_REVIEW_FILE_INVALID")
    if path.stat().st_size>32*1024**2: fail("MASK_REVIEW_FILE_BUDGET")
    return path


def read_binary_mask(path, size, *, allow_empty=False):
    with Image.open(path) as image:
        if image.size!=size or image.mode not in {"1","L"}: fail("MASK_REVIEW_MASK_DIMENSIONS_OR_MODE")
        mask=np.asarray(image.convert("L"))
    if not np.isin(mask,[0,255]).all() or (not allow_empty and not mask.any()): fail("MASK_REVIEW_NONEMPTY_BINARY_MASK_REQUIRED")
    return mask


@dataclass(frozen=True)
class MaskReviewBundle:
    directory: Path
    payload: dict
    source_root_override: Path | None = None

    @property
    def source_root(self):
        return Path(self.source_root_override if self.source_root_override is not None else self.payload['dataset_locator']).resolve()

    @property
    def candidates(self): return self.payload["candidates"]

    def candidate(self, identity):
        row=next((r for r in self.candidates if r["candidate_id"]==identity),None)
        if row is None: fail("MASK_REVIEW_CANDIDATE_NOT_FOUND")
        return row

    def pixels(self,row):
        rgb_path=local_file(self.directory,row["rgb_path"]); mask_path=local_file(self.directory,row["mask_path"])
        if _sha256_bytes(rgb_path.read_bytes())!=row["rgb_png_sha256"] or _sha256_bytes(mask_path.read_bytes())!=row["mask_sha256"]:
            fail("MASK_REVIEW_CONTENT_CHANGED")
        with Image.open(rgb_path) as image:
            if image.size!=(row["width"],row["height"]) or image.width*image.height>4096*2160: fail("MASK_REVIEW_RGB_DIMENSIONS")
            rgb=np.asarray(image.convert("RGB")).copy()
        if _sha256_bytes(rgb.tobytes())!=row["rgb_sha256"]: fail("MASK_REVIEW_RGB_CHANGED")
        return rgb,read_binary_mask(mask_path,(row["width"],row["height"]))


def load_mask_bundle(path, *, verify_source=True, source_root=None):
    path=Path(path).resolve()
    if not path.is_file() or path.stat().st_size>2*1024**2: fail("MASK_REVIEW_BUNDLE_INVALID")
    payload=json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema")!=BUNDLE_SCHEMA or bundle_hash(payload)!=payload.get("bundle_hash"):
        fail("MASK_REVIEW_BUNDLE_HASH_OR_SCHEMA")
    rows=payload.get("candidates")
    if not isinstance(rows,list) or not 1<=len(rows)<=20: fail("MASK_REVIEW_CANDIDATE_BUDGET")
    producer=payload.get("producer",{})
    if not producer.get("name") or not producer.get("version"):
        fail("MASK_REVIEW_PRODUCER_REQUIRED")
    for key in ("weights_sha256","implementation_sha256","config_sha256"):
        value=producer.get(key,"")
        if not isinstance(value,str) or not re.fullmatch(r"sha256:[0-9a-f]{64}",value):
            fail("MASK_REVIEW_PRODUCER_HASH_REQUIRED")
    ids=[]; bundle=MaskReviewBundle(path.parent,payload,Path(source_root).resolve() if source_root is not None else None)
    for row in rows:
        if any(type(row.get(k)) is not int or row[k]<minimum for k,minimum in
                (("frame_one_based",1),("pts_us",0),("width",1),("height",1))):
            fail("MASK_REVIEW_FRAME_FIELDS_INVALID")
        if row.get("status")!="UNREVIEWED" or row.get("eligibility_blockers"):
            fail("MASK_REVIEW_BUNDLE_MUST_BE_UNREVIEWED_AND_ELIGIBLE")
        if candidate_fingerprint(payload["source"],payload["producer"],row)!=row.get("candidate_id"):
            fail("MASK_REVIEW_CANDIDATE_FINGERPRINT")
        ids.append(row["candidate_id"]);bundle.pixels(row)
    if len(ids)!=len(set(ids)): fail("MASK_REVIEW_DUPLICATE_CANDIDATE")
    if verify_source: verify_bundle_source(bundle)
    return bundle


def verify_bundle_source(bundle):
    from .replay_review_workbench import ReplayReviewSession
    from .gameplay_strategy_teaching import teaching_records,validate_teaching_reference
    from .gameplay_spatial_teaching import spatial_seed_fingerprint
    from .gameplay_video import video_assets
    source=bundle.payload["source"]
    session=ReplayReviewSession(bundle.source_root,cache_budget_bytes=8*1024**2,read_only=True)
    try:
        project=session.project
        if project.project_id!=source["dataset_id"] or project.project_hash!=source["project_hash"]:
            fail("MASK_REVIEW_SOURCE_CHANGED")
        record=next((r for r in teaching_records(project) if r.record_id==source["record_id"]),None)
        if record is None or record.revision!=source["record_revision"] or record.sequence_id!=source["sequence_id"]:
            fail("MASK_REVIEW_TEACHING_CHANGED")
        validate_teaching_reference(project,record,root=session.store.root)
        seed=next((s for s in record.spatial_keyframes if spatial_seed_fingerprint(s)==source["seed_fingerprint"]),None)
        if seed is None or seed.role!="player" or seed.origin!="manual" or seed.review!="human_reviewed":
            fail("MASK_REVIEW_HUMAN_SEED_REQUIRED")
        asset=next((a for a in video_assets(project) if a["sequence_id"]==record.sequence_id),None)
        if asset is None:fail("MASK_REVIEW_RECORDED_VIDEO_SOURCE_REQUIRED")
        if asset["media_sha256"]!=source["video_sha256"] or asset["index_sha256"]!=source["index_sha256"]:
            fail("MASK_REVIEW_VIDEO_IDENTITY_CHANGED")
        for row in bundle.candidates:
            expected=record.sequence_id+f".frame.{row['frame_one_based']-1}"
            if row["frame_id"]!=expected or type(row["pts_us"]) is not int: fail("MASK_REVIEW_FRAME_IDENTITY")
            rgb=session.video_frame_for_id(row["frame_id"],expected_project_hash=source["project_hash"])
            if ((rgb.width,rgb.height)!=(row["width"],row["height"]) or rgb.pts_us!=row["pts_us"]
                    or _sha256_bytes(rgb.rgb)!=row["rgb_sha256"]):
                fail("MASK_REVIEW_FRAME_OR_PTS_CHANGED")
        if session.store.load().project_hash!=source["project_hash"]: fail("MASK_REVIEW_SOURCE_CHANGED")
    finally: session.close()


def mask_review_receipt(bundle, row, *, decision, visibility, class_name, inspected):
    if inspected is not True: fail("MASK_REVIEW_EXPLICIT_INSPECTION_REQUIRED")
    if decision not in DECISIONS: fail("MASK_REVIEW_DECISION_INVALID")
    if visibility not in {"UNKNOWN","COMPLETE","PARTIAL"}: fail("MASK_REVIEW_VISIBILITY_INVALID")
    if not isinstance(class_name,str) or len(class_name)>128:fail("MASK_REVIEW_CLASS_INVALID")
    if decision=="QUALIFIED" and (visibility=="UNKNOWN" or not isinstance(class_name,str) or not class_name.strip()):
        fail("MASK_REVIEW_CLASS_AND_VISIBILITY_REQUIRED")
    return {"schema":"human_video_mask_review_v0_1","candidate_id":row["candidate_id"],
        "bundle_hash":bundle.payload["bundle_hash"],"decision":decision,"human_inspected":True,
        "visibility":visibility,"semantic_class_name":class_name.strip(),"origin":"explicit_human_review",
        "original_mask_sha256":row["mask_sha256"],"effective_mask_sha256":row["mask_sha256"]}


def require_separate_destination(bundle,project_root):
    if Path(project_root).resolve().is_relative_to(bundle.source_root):
        fail('MASK_REVIEW_SOURCE_READ_ONLY_SELECT_SEPARATE_ASSET_DATASET')


def prepare_reviewed_asset(bundle,row,receipt,project_root):
    from dataclasses import replace
    from .asset_dataset_importer import _prepare_asset,AssetImportProfile,_PreparedAsset
    from .training_dataset_project import BoundingBox
    if (receipt.get("decision")!="QUALIFIED" or receipt.get("human_inspected") is not True
            or receipt.get("bundle_hash")!=bundle.payload["bundle_hash"] or receipt.get("candidate_id")!=row["candidate_id"]
            or receipt.get("original_mask_sha256")!=row["mask_sha256"] or receipt.get("visibility") not in {"COMPLETE","PARTIAL"}
            or not receipt.get("semantic_class_name")): fail("MASK_REVIEW_NOT_QUALIFIED")
    rgb,mask=bundle.pixels(row);original=local_file(bundle.directory,row["mask_path"]).read_bytes()
    if receipt.get("correction_relative_path"):
        correction=local_file(Path(project_root),receipt["correction_relative_path"])
        if _sha256_bytes(correction.read_bytes())!=receipt["effective_mask_sha256"]:fail("MASK_REVIEW_CORRECTION_CHANGED")
        mask=read_binary_mask(correction,(row["width"],row["height"]))
    elif receipt["effective_mask_sha256"]!=row["mask_sha256"]:fail("MASK_REVIEW_EFFECTIVE_MASK_CHANGED")
    rgba=np.dstack((rgb,mask));provenance={"source":bundle.payload["source"],"producer":bundle.payload["producer"],
        "frame_id":row["frame_id"],"frame_one_based":row["frame_one_based"],"pts_us":row["pts_us"],
        "rgb_sha256":row["rgb_sha256"],"review":receipt,"candidate_id":row["candidate_id"]}
    item=_prepare_asset(rgba,source_sha256=row["rgb_sha256"],source_name=row["frame_id"],
        source_region=BoundingBox(0.0,0.0,float(row["width"]),float(row["height"])),profile=AssetImportProfile(extras={"reviewed_mask_identity":_sha256_value(provenance)}),
        had_alpha=True,source_kind="human_reviewed_video_mask")
    relative=f"asset_library/masks/{item.record.asset_id}.original.png"
    extras={**item.record.extras,"reviewed_mask_provenance":provenance,
        "provenance_files":[{"path":relative,"sha256":_sha256_bytes(original)}]}
    if receipt.get("correction_relative_path"):
        extras["provenance_files"].append({"path":receipt["correction_relative_path"],"sha256":receipt["effective_mask_sha256"]})
    return _PreparedAsset(replace(item.record,extras=extras),item.sprite_png,item.mask_png,((relative,original),))


def prepare_candidate_batches(directory, output, *, maximum=60, first_frame=None, last_frame=None,
        minimum_gap=3, minimum_difference=.008, cancelled=lambda:False, project_id=None, source_root=None):
    """Unreviewed transport batches from the shared offline producer, not a Store.

    Shape/texture distance ranks visual coverage, never a pose/identity score.
    Empty/flagged masks and all masks after first loss remain excluded.
    """
    import shutil
    import tempfile
    if project_id is not None:
        import re
        if not isinstance(project_id,str) or not re.fullmatch(r'kproj_[0-9a-f]{32}',project_id):fail('MASK_CANDIDATE_PROJECT_ID_INVALID')
    from .gameplay_spatial_teaching import validate_prepared, digest
    from .replay_review_workbench import ReplayReviewSession
    from .gameplay_video import video_assets
    if type(maximum) is not int or not 1 <= maximum <= 60 or type(minimum_gap) is not int or not 1 <= minimum_gap <= 150:
        fail("MASK_CANDIDATE_BUDGET")
    if not 0 <= minimum_difference <= 1: fail("MASK_CANDIDATE_DISTANCE_INVALID")
    directory=Path(directory).resolve();output=Path(output).resolve()
    for name in ("window.json","A2.analysed.json"):
        if (directory/name).stat().st_size > 8*1024**2: fail("MASK_CANDIDATE_REPORT_BUDGET")
    manifest=json.loads((directory/'window.json').read_text('utf-8'));validate_prepared(manifest,directory,source_root=source_root)
    result=json.loads((directory/'A2.analysed.json').read_text('utf-8'))
    if result.get('prompt_calls') != 1 or result.get('reverse') is not False: fail('MASK_CANDIDATE_FORWARD_SINGLE_SEED_REQUIRED')
    source_root=Path(source_root if source_root is not None else manifest['dataset_root']).resolve()
    if output.exists() or output.is_relative_to(source_root) or output.is_relative_to(directory):
        fail('MASK_CANDIDATE_NEW_OUTPUT_REQUIRED')
    low=manifest['frames'][0]['frame_one_based'] if first_frame is None else first_frame
    high=manifest['frames'][-1]['frame_one_based'] if last_frame is None else last_frame
    if type(low) is not int or type(high) is not int or not manifest['frames'][0]['frame_one_based'] <= low <= high <= manifest['frames'][-1]['frame_one_based']:
        fail('MASK_CANDIDATE_RANGE_INVALID')
    records=result.get('records',[])
    if not 1 <= len(records) <= len(manifest['frames']): fail('MASK_CANDIDATE_RECORD_BUDGET')
    pool=[];excluded=[];lost=False;prior_box=None;prior_area=None
    for index,row in enumerate(records):
        if cancelled(): raise InterruptedError('MASK_CANDIDATE_CANCELLED')
        mapped=manifest['frames'][index]
        if any(row.get(k)!=mapped[k] for k in ('frame_id','frame_one_based','pts_us','decoded_rgb_sha256','jpeg','width','height')):
            fail('MASK_CANDIDATE_FRAME_MAPPING_CHANGED')
        path=local_file(directory,row['mask'])
        if digest(path)!=row['mask_sha256']: fail('MASK_CANDIDATE_ARTIFACT_CHANGED')
        pixels=read_binary_mask(path,(row['width'],row['height']),allow_empty=True)
        mask=Image.fromarray(pixels);box=mask.getbbox();area=int(np.count_nonzero(pixels))
        if area != row['mask_area_px'] or (list(box) if box else None)!=row['bbox_xyxy']:fail('MASK_CANDIDATE_GEOMETRY_CHANGED')
        if not area:lost=True
        reasons=list(row.get('diagnostic_flags',[]))
        import cv2
        count,_,stats,_=cv2.connectedComponentsWithStats((pixels>0).astype(np.uint8),connectivity=8)
        if area and int(stats[1:,cv2.CC_STAT_AREA].max())/area<.5:reasons.append('FRAGMENTED_MASK')
        if prior_area:
            if area/prior_area<.25:reasons.append('AREA_COLLAPSE')
            if area/prior_area>4:reasons.append('AREA_EXPANSION')
            if box and prior_box:
                import math
                if math.hypot((box[0]+box[2]-prior_box[0]-prior_box[2])/2,(box[1]+box[3]-prior_box[1]-prior_box[3])/2)>math.hypot(prior_box[2]-prior_box[0],prior_box[3]-prior_box[1])*.5:
                    reasons.append('MASK_CENTER_JUMP')
        prior_area=area;prior_box=box
        if lost:reasons.append('IDENTITY_CONTINUITY_UNREVIEWED_AFTER_LOSS')
        if reasons:
            excluded.append({'frame_one_based':row['frame_one_based'],'reasons':sorted(set(reasons))});continue
        if not low <= row['frame_one_based'] <= high:continue
        shape=np.asarray(mask.crop(box).resize((24,24)),dtype=np.float32).ravel()/255
        with Image.open(local_file(directory/'input',row['jpeg'])) as image:
            texture=np.asarray(image.convert('L').crop(box).resize((24,24)),dtype=np.float32).ravel()/255*shape
        aspect=np.clip(np.log((box[2]-box[0])/(box[3]-box[1])),-2,2)
        pool.append((row,np.concatenate((shape,texture,np.full(64,aspect,dtype=np.float32)))))
    if not pool:fail('MASK_CANDIDATE_NO_ELIGIBLE_MASK')
    selected=[0]
    while len(selected)<min(maximum,len(pool)):
        choices=[i for i in range(len(pool)) if i not in selected and all(abs(pool[i][0]['frame_one_based']-pool[j][0]['frame_one_based'])>=minimum_gap for j in selected)]
        if not choices:break
        scores={i:min(float(np.mean((pool[i][1]-pool[j][1])**2)) for j in selected) for i in choices}
        choice=max(choices,key=lambda i:(scores[i],-pool[i][0]['frame_one_based']))
        if scores[choice] < minimum_difference:break
        selected.append(choice)
    rows=[pool[i][0] for i in sorted(selected,key=lambda i:pool[i][0]['frame_one_based'])]
    output.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix='.video-mask-candidates-',dir=output.parent)).resolve()
    session=None
    try:
        session=ReplayReviewSession(source_root,cache_budget_bytes=8*1024**2,read_only=True)
        asset=next(a for a in video_assets(session.project) if a['sequence_id']==manifest['sequence_id'])
        source={k:manifest[v] for k,v in {'dataset_id':'project_id','project_hash':'project_hash','sequence_id':'sequence_id','record_id':'record_id','record_revision':'record_revision','seed_fingerprint':'seed_fingerprint'}.items()}
        source.update(video_sha256=asset['media_sha256'],index_sha256=asset['index_sha256'])
        model=result['model_assets'];producer={'name':'sam2_video_predictor','version':model['official_commit'],
            'weights_sha256':'sha256:'+model['checkpoint_sha256'],'implementation_sha256':'sha256:'+model['predictor_sha256'],
            'config_sha256':'sha256:'+model['config_sha256'],'preprocessing':manifest['preprocessing']}
        batches=[]
        for offset in range(0,len(rows),20):
            folder=stage/f'batch-{offset//20+1:03d}';folder.mkdir();(folder/'frames').mkdir();(folder/'masks').mkdir()
            candidates=[]
            for row in rows[offset:offset+20]:
                if cancelled():raise InterruptedError('MASK_CANDIDATE_CANCELLED')
                rgb=session.video_frame_for_id(row['frame_id'],expected_project_hash=manifest['project_hash'])
                if _sha256_bytes(rgb.rgb)!='sha256:'+row['decoded_rgb_sha256'] or rgb.pts_us!=row['pts_us']:fail('MASK_CANDIDATE_ORIGINAL_RGB_OR_PTS_CHANGED')
                image=png(Image.frombytes('RGB',(rgb.width,rgb.height),rgb.rgb));mask=local_file(directory,row['mask']).read_bytes()
                rel=f"{row['frame_one_based']:06d}.png";(folder/'frames'/rel).write_bytes(image);(folder/'masks'/rel).write_bytes(mask)
                candidate={k:row[k] for k in ('frame_id','frame_one_based','pts_us','width','height','bbox_xyxy','mask_area_px')}
                candidate.update(rgb_path='frames/'+rel,mask_path='masks/'+rel,rgb_sha256=_sha256_bytes(rgb.rgb),rgb_png_sha256=_sha256_bytes(image),mask_sha256=_sha256_bytes(mask),
                    within_teaching_range=row.get('within_teaching_range',True),status='UNREVIEWED',eligibility_blockers=[],score_semantics='diversity ranking only; identity/visibility UNKNOWN')
                candidate['candidate_id']=candidate_fingerprint(source,producer,candidate);candidates.append(candidate)
            payload={'schema':BUNDLE_SCHEMA,'dataset_locator':str(source_root),'source':source,'producer':producer,'candidates':candidates}
            payload['bundle_hash']=bundle_hash(payload);path=folder/'mask_candidates.json';path.write_text(json.dumps(payload,ensure_ascii=False,indent=2),'utf-8');load_mask_bundle(path)
            batches.append({'path':path.relative_to(stage).as_posix(),'sha256':_sha256_bytes(path.read_bytes()),'count':len(candidates)})
        report={'schema':'reviewable_mask_batches_v1','batches':batches,'selected':len(rows),'eligible':len(pool),'excluded':excluded,
            'range':[low,high],'minimum_gap':minimum_gap,'minimum_difference':minimum_difference,'status':'UNREVIEWED',
            'coverage':'visual shape/texture only; actions, controlled identity and independent validation coverage UNKNOWN'}
        if project_id is not None:
            report['project_context']={'project_id':project_id,'dataset_id':session.project.project_id,
                'sequence_id':manifest['sequence_id'],'source':source}
        (stage/'mask_batches.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf-8')
        if output.exists():fail('MASK_CANDIDATE_NEW_OUTPUT_REQUIRED')
        stage.rename(output)
        return output/'mask_batches.json'
    finally:
        if session is not None:session.close()
        if stage.exists() and stage.parent==output.parent.resolve() and stage.name.startswith('.video-mask-candidates-'):
            shutil.rmtree(stage)


def review_batch_paths(path, *, source_root=None):
    path=Path(path).resolve()
    if path.stat().st_size>2*1024**2:fail('MASK_REVIEW_BUNDLE_INVALID')
    data=json.loads(path.read_text('utf-8'))
    if data.get('schema')==BUNDLE_SCHEMA:return [path]
    if data.get('schema')!='reviewable_mask_batches_v1' or not 1<=len(data.get('batches',[]))<=3:fail('MASK_REVIEW_BATCH_INDEX_INVALID')
    paths=[]
    for row in data['batches']:
        child=local_file(path.parent,row['path'])
        if _sha256_bytes(child.read_bytes())!=row['sha256']:fail('MASK_REVIEW_BATCH_CHANGED')
        load_mask_bundle(child,source_root=source_root);paths.append(child)
    return paths


def export_mask_candidates(directory,output,*,maximum=12):
    """Compatibility entry for the original diagnostic caller; same formal consumer."""
    if not 1<=maximum<=20:fail('MASK_CANDIDATE_BUDGET')
    index=prepare_candidate_batches(directory,output,maximum=maximum,minimum_difference=0)
    import copy
    path=review_batch_paths(index)[0];payload=copy.deepcopy(load_mask_bundle(path).payload)
    for row in payload['candidates']:
        for key in ('rgb_path','mask_path'):row[key]=path.parent.relative_to(Path(output)).as_posix()+'/'+row[key]
    payload['bundle_hash']=bundle_hash(payload)
    (Path(output)/'mask_candidates.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),'utf-8')
    return payload


def import_reviewed_scene_annotations(store, library_store, bundle_path, candidate_ids, *, partition,
        full_scene_reviewed, expected_revision, expected_project_hash, expected_library_revision,source_root=None):
    """Explicit human-qualified real PNG/BBox ingress through the existing Store transaction."""
    from .training_dataset_project import GeneratedFrameSpec, GeneratedAnnotationSpec, BoundingBox
    bundle=load_mask_bundle(bundle_path,source_root=source_root);require_separate_destination(bundle,store.root)
    if bundle.source_root.is_relative_to(store.root):fail('MASK_REVIEW_SOURCE_READ_ONLY_SELECT_SEPARATE_ASSET_DATASET')
    if full_scene_reviewed is not True:fail('MASK_REVIEW_FULL_SCENE_INSPECTION_REQUIRED')
    if partition not in {'train','val','test'}:fail('MASK_REVIEW_PARTITION_REQUIRED')
    library=library_store.load()
    if library.revision!=expected_library_revision:fail('ASSET_LIBRARY_REVISION_CONFLICT')
    project=store.load();ids=tuple(dict.fromkeys(candidate_ids))
    class_ids_by_name = project.class_ids_by_name()
    if not ids or len(ids)>20:fail('MASK_REVIEW_SELECTION_REQUIRED')
    samples=[]
    for identity in ids:
        row=bundle.candidate(identity);receipt=library.extras.get(REVIEW_KEY,{}).get(identity,{})
        # Reuse qualification, correction/hash and class proof from asset ingestion.
        prepare_reviewed_asset(bundle,row,receipt,library_store.project_root)
        rgb,mask=bundle.pixels(row)
        if receipt.get('correction_relative_path'):
            mask=read_binary_mask(local_file(library_store.project_root,receipt['correction_relative_path']),(row['width'],row['height']))
        box=Image.fromarray(mask).getbbox();name=receipt['semantic_class_name']
        cls = class_ids_by_name.get(name)
        if cls is None:fail('MASK_REVIEW_EXACT_DESTINATION_CLASS_REQUIRED')
        proof={**bundle.payload['source'],'producer':bundle.payload['producer'],'source_frame_id':row['frame_id'],
            'frame_one_based':row['frame_one_based'],'pts_us':row['pts_us'],'rgb_sha256':row['rgb_sha256'],'candidate_id':identity,
            'review':receipt,'library_hash':library.library_hash,'full_scene_reviewed':True,'effective_mask_sha256':receipt['effective_mask_sha256']}
        samples.append(GeneratedFrameSpec(payload=png(Image.fromarray(rgb)),suffix='.png',source_kind='human_reviewed_video_frame',source_name=row['frame_id'],
            extras={'reviewed_video_source':proof},annotations=(GeneratedAnnotationSpec(class_id=cls,
                bbox=BoundingBox(float(box[0]),float(box[1]),float(box[2]-box[0]),float(box[3]-box[1])),
                source='model_prelabeled',review_status='confirmed',extras={'reviewed_video_source':proof}),)))
    verify_bundle_source(bundle)
    if library_store.load().library_hash!=library.library_hash:fail('ASSET_LIBRARY_REVISION_CONFLICT')
    return store.commit_generated_frames(samples,expected_revision=expected_revision,expected_project_hash=expected_project_hash,
        source_partitions={bundle.payload['source']['video_sha256']:partition})
