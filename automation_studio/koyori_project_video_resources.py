"""Video workbench bindings through the existing PJF Index/Context/Recovery.

Only asset-id selections live in Project Context. Domain stores own videos,
reviews and assets; the output marker identifies a directory, not a second Store.
"""
from pathlib import Path
from dataclasses import dataclass
import hashlib, json, os, uuid

from .koyori_project_context import (load_project_context_store, ROLE_REPLAY_DATASET,
    ROLE_REVIEWED_ASSET_LIBRARY, ROLE_VIDEO_MASK_ENVIRONMENT, ROLE_VIDEO_CANDIDATE_ROOT)
from .koyori_project_asset_adoption import _adopt_entry, _asset_id, _locator_for_path
from .koyori_project_asset_index import KoyoriProjectAssetEntry, KoyoriProjectStableIdentity
from .koyori_project_asset_resolution import KoyoriProjectAssetResolver
from .training_dataset_project import AnnotationProjectStore

VIDEO_RESOURCE_ROLES=(ROLE_REPLAY_DATASET,ROLE_REVIEWED_ASSET_LIBRARY,
    ROLE_VIDEO_MASK_ENVIRONMENT,ROLE_VIDEO_CANDIDATE_ROOT)
VIDEO_RESOURCE_LABELS=dict(zip(VIDEO_RESOURCE_ROLES,('录像 Dataset','Reviewed Asset Library Dataset',
    '持久 SAM2 环境 assets.json','持久候选数据根目录')))
VIDEO_RESOURCE_LABELS[ROLE_REVIEWED_ASSET_LIBRARY]='已审核素材库 Dataset 根目录（不是候选目录或 asset_library 子目录）'
ROOT_MARKER='koyori_video_data_root.json'

def _json(path):
    if path.stat().st_size>64*1024:raise ValueError('VIDEO_RESOURCE_DESCRIPTOR_BUDGET')
    return json.loads(path.read_text('utf-8'))

def _sha(path):
    return 'sha256:'+hashlib.sha256(path.read_bytes()).hexdigest()

def inspect_video_resource(role,path,*,project_id):
    path=Path(path).expanduser().resolve(strict=True)
    fingerprint={}
    if role in (ROLE_REPLAY_DATASET,ROLE_REVIEWED_ASSET_LIBRARY):
        if path.name=='annotation_project.json':path=path.parent
        if not (path/'annotation_project.json').is_file():
            raise ValueError(VIDEO_RESOURCE_LABELS[role]+' 必须选择含 annotation_project.json 的 Dataset；候选输出目录不是素材库。')
        project=AnnotationProjectStore(path,read_only=True).load()
        if role==ROLE_REVIEWED_ASSET_LIBRARY:
            from .asset_dataset_importer import TrainingAssetLibraryStore
            TrainingAssetLibraryStore(path).load()
        identity=KoyoriProjectStableIdentity('annotation_project',{'project_id':project.project_id})
        kind='annotation_project'
    elif role==ROLE_VIDEO_MASK_ENVIRONMENT:
        from .gameplay_spatial_teaching import inspect_sam2_environment
        details=inspect_sam2_environment(path,persistent=True)
        identity=KoyoriProjectStableIdentity('offline_model_environment',
            {k:v for k,v in details.items() if k.endswith('_sha256') or k=='official_commit'})
        kind='offline_model_environment';fingerprint={'sha256':_sha(path)}
    elif role==ROLE_VIDEO_CANDIDATE_ROOT:
        if path.is_dir():path=path/ROOT_MARKER
        from .gameplay_spatial_teaching import require_persistent_offline_path
        require_persistent_offline_path(path)
        marker=_json(path)
        if marker.get('schema')!='koyori_video_data_root_v1' or marker.get('project_id')!=project_id or not marker.get('root_id'):
            raise ValueError('VIDEO_DATA_ROOT_PROJECT_IDENTITY_MISMATCH')
        identity=KoyoriProjectStableIdentity('video_data_root',{'project_id':project_id,'root_id':marker['root_id']})
        kind='video_candidate_root';fingerprint={'sha256':_sha(path)}
    else:raise ValueError('VIDEO_RESOURCE_ROLE_UNSUPPORTED')
    return path,kind,identity,fingerprint

@dataclass(frozen=True)
class VideoResource:
    role:str
    path:Path|None
    status:str
    reason:str=''

def resolve_video_resource(manifest,role):
    store=load_project_context_store(manifest);context=store.load()
    asset_id=context.selections.get(role)
    if not asset_id:return VideoResource(role,None,'UNSET','尚未配置'+VIDEO_RESOURCE_LABELS[role])
    try:
        resolution=KoyoriProjectAssetResolver(store.asset_index_store).resolve_asset(asset_id)
        if resolution.status!='RESOLVED':raise ValueError(resolution.status+': '+resolution.reason+'；请通过项目资源恢复 / Relink 处理')
        asset=next(a for a in store.asset_index_store.load().index.assets if a.asset_id==asset_id)
        path,kind,identity,_=inspect_video_resource(role,resolution.resolved_path,project_id=context.project_id)
        if kind!=asset.asset_kind or identity.to_dict()!=asset.stable_identity.to_dict():
            raise ValueError('VIDEO_RESOURCE_IDENTITY_CHANGED')
        return VideoResource(role,path.parent if role==ROLE_VIDEO_CANDIDATE_ROOT else path,'RESOLVED')
    except Exception as exc:return VideoResource(role,None,'BLOCKED',f'{type(exc).__name__}: {exc}')

def save_video_resources(manifest,paths,*,expected_project_id,expected_context_revision,expected_index_revision):
    """Explicit user Save. Validate first, register through PJF9, then one Context CAS.

    An index CAS conflict may retain valid *unselected* registrations, never a
    partially changed role selection. No input, import/review, or training occurs.
    """
    store=load_project_context_store(manifest);context=store.load();index=store.asset_index_store.load().index
    if context.project_id!=expected_project_id:raise ValueError('VIDEO_RESOURCE_PROJECT_CHANGED')
    if context.context_revision!=expected_context_revision or index.index_revision!=expected_index_revision:
        raise ValueError('VIDEO_RESOURCE_CONFIGURATION_CHANGED_RELOAD')
    if set(paths)!=set(VIDEO_RESOURCE_ROLES):raise ValueError('VIDEO_RESOURCE_ALL_FOUR_REQUIRED')
    checked={}
    for role in VIDEO_RESOURCE_ROLES[:-1]:
        if role==ROLE_VIDEO_MASK_ENVIRONMENT and not str(paths[role]).strip():continue
        checked[role]=inspect_video_resource(role,paths[role],project_id=context.project_id)
    source=checked[ROLE_REPLAY_DATASET][0];library=checked[ROLE_REVIEWED_ASSET_LIBRARY][0]
    if source==library:raise ValueError('VIDEO_RECORDING_AND_REVIEW_LIBRARY_MUST_BE_DISTINCT')
    root=Path(paths[ROLE_VIDEO_CANDIDATE_ROOT]).expanduser().resolve(strict=True)
    from .gameplay_spatial_teaching import require_persistent_offline_path
    require_persistent_offline_path(root)
    if not root.is_dir() or root.is_relative_to(source) or root.is_relative_to(library):
        raise ValueError('VIDEO_CANDIDATE_ROOT_MUST_BE_OUTSIDE_SOURCE_AND_LIBRARY')
    marker=root/ROOT_MARKER
    if not marker.exists():
        # Only a user-confirmed data directory gets this bounded identity marker.
        import tempfile
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=root,prefix='.video-root-',delete=False) as f:
            pending=Path(f.name)
            json.dump({'schema':'koyori_video_data_root_v1','project_id':context.project_id,'root_id':uuid.uuid4().hex},f)
            f.flush();os.fsync(f.fileno())
        try:
            try:os.link(pending,marker)  # complete bytes, atomic no-replace publication
            except FileExistsError:pass  # the other writer's identity is still verified below
        finally:pending.unlink()
    checked[ROLE_VIDEO_CANDIDATE_ROOT]=inspect_video_resource(ROLE_VIDEO_CANDIDATE_ROOT,marker,project_id=context.project_id)
    selected={};revision=index.index_revision
    for role,(path,kind,identity,fingerprint) in checked.items():
        ownership,locator=_locator_for_path(project_root=store.project_root,path=path,repository_hint='video_workbench')
        entry=KoyoriProjectAssetEntry(_asset_id(kind,identity),kind,ownership,identity,locator,
            fingerprint,'annotation_project_manifest' if kind=='annotation_project' else 'video_workbench',VIDEO_RESOURCE_LABELS[role])
        result=_adopt_entry(manifest,role=role,entry=entry,register_only=True,
            expected_index_revision=revision,expected_context_revision=expected_context_revision)
        selected[role]=result.asset_id;revision=result.index_revision
    return store.set_selections(selected,expected_revision=expected_context_revision)

def resource_form_paths(manifest):
    return {r:resolve_video_resource(manifest,r) for r in VIDEO_RESOURCE_ROLES}

def verify_video_resource_resolution(role,asset,resolution,project_id):
    from dataclasses import replace
    if resolution.status!='RESOLVED':return resolution
    try:
        _path,kind,identity,_fingerprint=inspect_video_resource(role,resolution.resolved_path,project_id=project_id)
        if kind!=asset.asset_kind or identity.to_dict()!=asset.stable_identity.to_dict():
            raise ValueError('VIDEO_RESOURCE_IDENTITY_CHANGED')
        return replace(resolution,exact_identity_verified=True)
    except Exception as exc:
        return replace(resolution,status='DRIFTED',exact_identity_verified=False,
            reason=f'{type(exc).__name__}: {exc}')

def new_candidate_output(manifest,source_root):
    result=resolve_video_resource(manifest,ROLE_VIDEO_CANDIDATE_ROOT)
    if result.path is None:raise ValueError(result.reason)
    output=result.path/('video-candidates-'+uuid.uuid4().hex)
    if output.is_relative_to(Path(source_root).resolve()):raise ValueError('VIDEO_CANDIDATES_CANNOT_WRITE_SOURCE')
    return output

def candidate_history(manifest,source_root,*,limit=100):
    """Bounded discovery of existing batch records, not a parallel registry."""
    store=load_project_context_store(manifest);project_id=store.load().project_id
    root=resolve_video_resource(manifest,ROLE_VIDEO_CANDIDATE_ROOT)
    if root.path is None:return []
    source=AnnotationProjectStore(source_root,read_only=True).load()
    rows=[];seen=0
    for entry in root.path.iterdir():
        seen+=1
        if seen>1000:raise ValueError('VIDEO_CANDIDATE_HISTORY_BUDGET_USE_ADVANCED')
        if entry.is_symlink() or not entry.is_dir() or not entry.name.startswith('video-candidates-'):continue
        for p in (entry/'review/mask_batches.json',entry/'mask_batches.json'):
            if not p.is_file():continue
            if p.resolve().is_relative_to(root.path):
                data=_json(p);context=data.get('project_context',{})
                if context.get('project_id')==project_id and context.get('dataset_id')==source.project_id:
                    rows.append(p)
            if len(rows)>=limit:return sorted(rows,key=lambda p:p.stat().st_mtime_ns,reverse=True)
    return sorted(rows,key=lambda p:p.stat().st_mtime_ns,reverse=True)

def relink_video_resource(manifest,role,path):
    """UI selects a directory/file; existing Recovery owns the preview and commit."""
    from .koyori_project_recovery import preview_project_asset_relink,commit_project_asset_relink
    store=load_project_context_store(manifest)
    candidate=inspect_video_resource(role,path,project_id=store.load().project_id)[0]
    return preview_project_asset_relink(manifest,role,candidate)
