"""NLBA1 editor orchestration over BA projections and canonical authoring APIs.

This is a finite, user-stepped draft session, not a runtime owner or planner.
Only an explicitly accepted preview enters the normal editor undo/save boundary.
"""
from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from threading import Event
from uuid import uuid4

from automation_studio.brain_authoring_contract import (
    build_safe_brain_authoring_projection, _invoke_provider_bounded,
    _resource_identity_param_names,
    BRAIN_AUTHORING_EDITOR_STEP_SCHEMA as SCHEMA,
    editor_step_response_schema as response_schema,
    validate_editor_step_response as validate_response,
)
from automation_studio.blueprint_authoring_query import query_blueprint_authoring_capabilities
from automation_studio.game_control_profile import GameControlProfile
from automation_studio.blueprint_v2 import BlueprintV2Node, BlueprintV2Edge, load_blueprint_v2
from automation_studio.blueprint_v2.models import Position
from automation_studio.canonical_authoring_contract import compile_blueprint_authoring_preview, validate_blueprint_authoring_document
from automation_studio.canonical_parent_instance_authoring import plan_canonical_parent_instance_creation, apply_canonical_parent_instance_creation
from automation_studio.composition_resource_authoring import document_fingerprint, reuse_equivalent_resources, rebind_input_policy,inspect_composition_resources
from automation_studio.instance_authoring_projection import project_canonical_instances_for_authoring, instance_port_spec
from automation_studio.natural_language_goal_adapter import ConstrainedGoalModelProviderResult
from automation_studio.nodes.param_validation import validate_param_value
from automation_studio.nodes.port_compatibility import validate_new_authoring_connection, input_port_accepts_multiple_edges
from automation_studio.subblueprint_authoring import adapt_ordinary_definition, unique_definition_path, publish_definition_and_plan, validate_saved_definition_assets
from automation_studio.selected_graph_subblueprint_authoring import (
    SelectedGraphSubBlueprintRequest, extract_selected_graph_to_subblueprint,
)


def _hash(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def project_authoring_catalog(manifest_path):
    """Read existing Project authorities; no adoption, selection or index mutation."""
    from automation_studio.koyori_project_manifest import load_koyori_project_manifest
    from automation_studio.koyori_project_asset_index import KoyoriProjectAssetIndexStore
    from automation_studio.koyori_project_asset_resolution import KoyoriProjectAssetResolver
    document = load_koyori_project_manifest(manifest_path)
    store = KoyoriProjectAssetIndexStore(document)
    index = store.load()
    resolver = KoyoriProjectAssetResolver(store)
    paths, unavailable,asset_paths,summaries = [], [],{},[]
    for number,asset in enumerate(index.index.assets,1):
        summary={'ref':'project_asset_'+str(number),'kind':asset.asset_kind,'label':asset.display_name,
                 'ownership':asset.ownership,'qualification':'INDEX_DECLARATION_ONLY_NOT_BINDING_OR_APPROVAL'}
        summaries.append(summary)
        if asset.asset_kind != 'saved_blueprint':
            continue
        result = resolver.resolve_asset(asset.asset_id)
        summary['resolution_status']=result.status
        if result.status == 'RESOLVED' and result.resolved_path:
            paths.append(Path(result.resolved_path))
            asset_paths[asset.asset_id]=Path(result.resolved_path)
        else:
            unavailable.append({'label': asset.display_name, 'status': result.status})
    return {'project_id': document.manifest.project_id, 'display_name': document.manifest.display_name,
            'project_root':document.project_root,'revision': index.index.index_revision, 'paths': tuple(paths),
            'asset_paths':asset_paths,'asset_summaries':summaries,'unavailable': unavailable}


@dataclass
class AuthoringPreview:
    proposal: dict
    candidate: object
    compiled: bool
    diagnostics: tuple
    base_revision: str


class NaturalLanguageBlueprintSession:
    def __init__(self, project, source_path, registry, *, definitions=(), project_identity=None,
                 context_guard=None, max_rounds=16):
        self.path = Path(source_path).resolve(strict=True)
        self.registry = registry
        self.project_identity = deepcopy(project_identity or {'display_name': project.name})
        self.context_guard = context_guard or (lambda: True)
        if not 1 <= int(max_rounds) <= 24:
            raise ValueError('NLBA_ROUND_BUDGET_INVALID')
        self.max_rounds = int(max_rounds)
        self.requests = 0
        self.cancelled = Event()
        self.request_scope = 'nlba.draft.' + uuid4().hex
        self.history = [deepcopy(project)]
        self.initial_object_count=len(project.nodes)+len(project.subblueprint_instances)
        positions=[n.position for n in [*project.nodes,*project.subblueprint_instances]]
        self.layout_origin=(min((p.x for p in positions),default=0),max((p.y for p in positions),default=0))
        self.cursor = 0
        self.epoch = 0
        self.preview = None
        self.last_proposal = None
        self.last_receipt = None
        self.owned_files = {}
        self.cleanup_preserved_files=[]
        self.converted = {}
        self.pins = {}
        self.prepared_definitions = {}
        self.unavailable_definitions=[]
        self.definitions = {f'definition_{i+1}': Path(p).resolve(strict=True)
                            for i,p in enumerate(dict.fromkeys(Path(p).resolve() for p in definitions))}
        if len(self.definitions) > 32:
            raise ValueError('NLBA_DEFINITION_BUDGET_EXCEEDED')
        self._pin(self.path)
        for ref,path in list(self.definitions.items()):
            try:
                validate_saved_definition_assets(path)
                child=load_blueprint_v2(path)
                prepared=child if child.blueprint_interface else adapt_ordinary_definition(path,registry)[0]
                self._pin(path)
                self.prepared_definitions[path]=prepared
            except ValueError as exc:
                self.unavailable_definitions.append({'label':path.name,'reason':str(exc)[:600]})
                del self.definitions[ref]
        queried = query_blueprint_authoring_capabilities(registry, limit=4096)
        ids = [r['spec_id'] for r in queried['candidates']]
        self.allowed = tuple(key for key in ids if registry.has(key) and
            not any(p.param_type == 'path' or p.name in _resource_identity_param_names(registry.get(key))
                    for p in registry.get(key).params))
        self.catalog = build_safe_brain_authoring_projection(registry, allowed_authoring_ids=self.allowed,
            document_revision='editor', max_nodes=16, max_connections=32)
        self.all_nodes=deepcopy(self.catalog['nodes'])
        self.focused_ids={n.spec for n in project.nodes if n.spec in self.allowed}
        self.focused_ids=set(sorted(self.focused_ids)[:16])

    @property
    def candidate(self):
        return self.history[self.cursor]

    def _pin(self, path):
        path = Path(path).resolve(strict=True)
        if path in self.pins:
            return
        if len(self.pins) >= 256:
            raise ValueError('NLBA_DEPENDENCY_BUDGET_EXCEEDED')
        self.pins[path] = sha256(path.read_bytes()).hexdigest()
        for ref in load_blueprint_v2(path).subblueprints:
            self._pin(path.parent / ref.path)

    def check_current(self):
        if self.cancelled.is_set():
            raise ValueError('NLBA_CANCELLED')
        if self.context_guard() is not True:
            raise ValueError('NLBA_PROJECT_CONTEXT_CHANGED')
        for path, expected in {**self.pins, **self.owned_files}.items():
            if not path.is_file() or sha256(path.read_bytes()).hexdigest() != expected:
                raise ValueError('NLBA_SOURCE_CHANGED:' + path.name)

    def revision(self):
        return _hash([document_fingerprint(self.candidate), self.epoch, self.project_identity])

    def _objects(self, project):
        return {f'object_{i+1}': n.id if hasattr(n,'id') else n.instance_id
                for i,n in enumerate([*project.nodes,*project.subblueprint_instances])}

    def _ports(self, project, key, direction):
        node = project.node_map().get(key)
        if node is not None:
            spec = self.registry.get(node.spec)
            return spec.outputs if direction=='output' else spec.inputs
        projections = project_canonical_instances_for_authoring(project,self.registry,source_path=self.path)
        item = projections.get(key)
        if item is None:
            raise ValueError('NLBA_ENDPOINT_MISSING')
        if item.issues or item.interface_stale:
            raise ValueError('NLBA_INSTANCE_INTERFACE_INVALID_OR_STALE')
        return item.output_ports if direction=='output' else item.input_ports

    def projection(self):
        self.check_current()
        project = self.candidate
        objects = self._objects(project)
        reverse = {v:k for k,v in objects.items()}
        endpoints = []
        safe = {n['authoring_id']:n for n in self.catalog['nodes']}
        for ref,key in objects.items():
            node = project.node_map().get(key)
            params = {k:deepcopy(v) for k,v in node.params.items() if k in {p['name'] for p in safe.get(node.spec,{}).get('params',[])}} if node else {}
            endpoints.append({'ref':ref,'label':(node.title or node.spec) if node else '子蓝图实例',
                'authoring_id':node.spec if node else None,'params':params,
                'ports':[{'id':p.name,'direction':p.direction,'kind':p.layer,'type':p.port_type}
                    for direction in ('input','output') for p in self._ports(project,key,direction)
                    if p.authoring_visible and p.authoring_connectable]})
        resources=[]
        targets={}
        safe_policy_fields={'allowed_actions','allowed_coordinate_spaces','max_actions','max_total_duration_ms',
            'max_actions_per_second','max_action_burst','max_target_age_ms','max_dispatches','max_press_ms',
            'require_fresh_action_target','require_operator_presence','require_emergency_stop',
            'require_foreground_activation','allow_human_takeover','capture_scope','mode'}
        for i,r in enumerate(project.resources):
            row={'ref':f'resource_{i+1}','type':r.resource_type,'label':r.name or r.resource_type}
            if r.resource_type in {'supervised_desktop_io_policy','input_execution_policy'}:
                target=_hash([r.value.get(k) for k in ('window_binding_id','target_role','monitor_index','capture_scope')])
                targets.setdefault(target,'target_'+str(len(targets)+1))
                row['target_ref']=targets[target]
                row['existing_permissions_and_budgets']={k:deepcopy(v) for k,v in r.value.items() if k in safe_policy_fields}
            if r.resource_type == 'game_control_profile':
                # Expose only the actions declared by this exact saved resource,
                # not its physical keys, internal identity or input authority.
                profile = GameControlProfile.from_dict(r.value)
                row['declared_semantic_actions'] = [
                    {'action_id': binding.semantic_action.value, 'action_mode': binding.action_mode}
                    for binding in profile.bindings
                ]
                row['declaration_only'] = True
            resources.append(row)
        definitions = []
        for ref,path in self.definitions.items():
            original=load_blueprint_v2(path)
            child=self.prepared_definitions[path]
            authored_actions = sorted({
                str(node.params.get('semantic_action',
                    self.registry.get(node.spec).param_defaults()['semantic_action'])).strip()
                for node in original.nodes
                if node.enabled and node.spec == 'controller.bounded_verified_action_task'
                and str(node.params.get('semantic_action_mode', 'fixed') or 'fixed') == 'fixed'
            })
            definitions.append({'ref':ref,'label':child.name,'has_interface':bool(original.blueprint_interface),
                'ports':[{'id':p.interface_port_id,'direction':p.direction,'kind':p.edge_kind,'type':p.port_type}
                         for p in child.blueprint_interface.ports] if child.blueprint_interface else [],
                'authored_fixed_semantic_actions':authored_actions,
                'action_summary_scope':'enabled_direct_nodes_only_not_execution_or_permission',
                'adaptation':'canonical interface' if original.blueprint_interface else '正式普通蓝图接口适配；保留原始全部正常出口'})
        return {'revision':self.revision(),'project':{'name':self.project_identity.get('display_name',''),
                'assets':deepcopy(self.project_identity.get('available_project_assets',[])),
                'binding_rule':'Only current Blueprint resources or explicitly selected child dependencies are granted; use existing Resource Editor to add other resources.'},
            'nodes':[deepcopy(n) for n in self.all_nodes if n['authoring_id'] in self.focused_ids],
            'available_node_types':[{'authoring_id':n['authoring_id'],'label':n.get('label',''),
                                     'description':n.get('description','')[:160]} for n in self.all_nodes],
            'node_query':'QUERY_NODES obtains exact NodeSpec ports/params before ADD_NODE; separate read-only round',
            'entry_capable_authoring_ids':self.catalog['entry_capable_authoring_ids'],
            'objects':endpoints,'entry_ref':reverse.get(project.entry_node),
            'connections':[{'kind':e.kind,'src_ref':reverse[e.src_node],'src_port':e.src_port,
                            'dst_ref':reverse[e.dst_node],'dst_port':e.dst_port} for e in project.edges
                           if e.enabled and e.src_node in reverse and e.dst_node in reverse],
            'definitions':definitions,'resources':resources,
            'unavailable_definitions':[{'label':r['label'],'status':'NOT_CALLABLE'} for r in self.unavailable_definitions],
            'limits':{'edits_per_request':16,'requests_remaining':self.max_rounds-self.requests,
                      'total_objects':256,'total_edges':512},
            'authority':{'paths':False,'resource_values':False,'input':False,'runner':False,'save':False}}

    def propose(self, text, *, provider, provider_id, model_id, timeout_ms=30000):
        self.check_current()
        if not str(text).strip() or len(text)>8000:
            raise ValueError('NLBA_GOAL_REQUIRED_OR_TOO_LONG')
        if self.requests >= self.max_rounds:
            raise ValueError('NLBA_REQUEST_BUDGET_EXHAUSTED')
        if not provider_id or not model_id or not 1000<=int(timeout_ms)<=120000:
            raise ValueError('NLBA_PROVIDER_IDENTITY_OR_TIMEOUT_INVALID')
        projection = self.projection()
        request_id = 'nlba.' + uuid4().hex
        schema = response_schema(projection)
        payload = {'request_id':request_id,'provider_id':provider_id,'model_id':model_id,'timeout_ms':int(timeout_ms),
            'user_goal_text':{'text':str(text),'locale':'zh-CN'},'authoring_projection':projection,
            'response_schema':{'schema_id':SCHEMA,'editor_projection':projection},
            'authority':{'candidate_only':True,'direct_execution':False,'blueprint_mutation':False,'input':False}}
        if self.preview is not None:
            raise ValueError('NLBA_ACCEPT_OR_DISCARD_PREVIEW_FIRST')
        self.last_proposal=None
        payload['run_id']=self.request_scope  # Host cancellation scope; never a Runner invocation.
        self.requests += 1
        self.last_receipt={'request_id':request_id,'provider_id':provider_id,'model_id':model_id,
            'revision':projection['revision'],'input_authority':False,'execution_performed':False,
            'status':'REQUESTED','model_semantics_verified':False}
        result, elapsed, timed_out, exc = _invoke_provider_bounded(provider,payload,int(timeout_ms))
        self.last_receipt.update(elapsed_ms=elapsed,status='TIMEOUT' if timed_out else 'PROVIDER_EXCEPTION' if exc else 'PROVIDER_RETURNED',
                                 error_type=type(exc).__name__ if exc else '')
        self.check_current()
        if self.revision()!=projection['revision']:
            raise ValueError('NLBA_STALE_RESPONSE')
        if timed_out:
            raise ValueError('NLBA_PROVIDER_TIMEOUT：模型请求超时，原蓝图未修改；可检查正式模型状态后重新发起。')
        if exc:
            reason=''
            try:reason=json.loads(str(exc)).get('reason','')
            except (ValueError,TypeError):pass
            raise ValueError('NLBA_PROVIDER_EXCEPTION:'+type(exc).__name__+(':'+reason if reason else '')+
                '。未应用作者修改；请通过正常主界面检查 Resident、设备健康和当前推理资源。') from exc
        if not isinstance(result,ConstrainedGoalModelProviderResult) or not result.ok:
            raise ValueError('NLBA_PROVIDER_REJECTED:' + str(getattr(result,'error_code','INVALID_RESULT')))
        if (result.provider_id,result.model_id,result.request_id)!=(provider_id,model_id,request_id):
            raise ValueError('NLBA_PROVIDER_IDENTITY_MISMATCH')
        if not result.schema_constrained or result.candidate_count!=1 or result.finish_reason!='schema_complete':
            raise ValueError('NLBA_PROVIDER_SCHEMA_ATTESTATION_INVALID')
        if result.tool_call_count or result.direct_execution or result.side_effect_performed:
            raise ValueError('NLBA_PROVIDER_AUTHORITY_VIOLATION')
        proposal = validate_response(result.candidate,schema)
        self.last_proposal=deepcopy(proposal)  # Bounded in-memory preview only; never an automatic log.
        self.preview = None
        if proposal['status']!='PROPOSE':
            return proposal
        queries=[e for e in proposal['edits'] if e['op']=='QUERY_NODES']
        if queries:
            if len(proposal['edits'])!=1:raise ValueError('NLBA_QUERY_MUST_BE_READ_ONLY_ROUND')
            self.focused_ids=set(queries[0]['authoring_ids'])
            self.epoch+=1
            return {'status':'NO_CHANGE','summary':proposal['summary']+' · 已通过正式作者查询取得节点端口和参数；未修改蓝图。'}
        before_files = set(self.owned_files)
        try:
            candidate = self._apply(proposal)
            self.check_current()
            compiled,diagnostics = self.validate(candidate)
            preview = AuthoringPreview(proposal,candidate,compiled,diagnostics,projection['revision'])
            self.preview = preview
            self.last_receipt.update(status='AUTHORING_PREVIEW',compiled=compiled)
            return preview
        except Exception:
            self._cleanup(set(self.owned_files)-before_files)
            raise

    def _parameter(self, node, name, value):
        spec = self.registry.get(node.spec)
        allowed = {p['name'] for n in self.catalog['nodes'] if n['authoring_id']==node.spec for p in n['params']}
        param = next((p for p in spec.params if p.name==name),None)
        if name not in allowed or param is None or validate_param_value(param,value):
            raise ValueError('NLBA_PARAM_NOT_AUTHORIZED_OR_INVALID:' + str(name))
        node.params[name] = deepcopy(value)

    def _apply(self, proposal):
        project = deepcopy(self.candidate)
        objects = self._objects(project)
        resources = {f'resource_{i+1}':r.id for i,r in enumerate(project.resources)}
        def real(ref):
            if ref not in objects:raise ValueError('NLBA_OBJECT_REF_UNKNOWN')
            return objects[ref]
        for edit in proposal['edits']:
            self.check_current()
            op = edit['op']
            if op in {'ADD_NODE','INSERT_BLUEPRINT'}:
                local = edit['local_ref']
                if local in objects:raise ValueError('NLBA_LOCAL_REF_DUPLICATE')
                ordinal=max(0,len(project.nodes)+len(project.subblueprint_instances)-self.initial_object_count)
                position=Position(self.layout_origin[0]+(ordinal%6)*320,self.layout_origin[1]+240+(ordinal//6)*200)
                if op=='ADD_NODE':
                    spec = self.registry.get(edit['authoring_id'])
                    if spec.spec_id not in self.allowed:raise ValueError('NLBA_NODE_NOT_AUTHORIZED')
                    node = BlueprintV2Node('nlba_'+uuid4().hex,spec.spec_id,spec.label,position,params=deepcopy(spec.param_defaults()))
                    for k,v in edit['params'].items():self._parameter(node,k,v)
                    project.nodes.append(node);objects[local]=node.id
                else:
                    path = self.definitions.get(edit['definition_ref'])
                    if path is None:raise ValueError('NLBA_DEFINITION_NOT_AUTHORIZED')
                    child = load_blueprint_v2(path)
                    if child.blueprint_interface:
                        plan = plan_canonical_parent_instance_creation(project,parent_path=self.path,child_path=path,registry=self.registry,position=position)
                    elif path in self.converted and self.converted[path].is_file():
                        plan = plan_canonical_parent_instance_creation(project,parent_path=self.path,child_path=self.converted[path],registry=self.registry,position=position)
                    else:
                        child = deepcopy(self.prepared_definitions[path])
                        target = unique_definition_path(path.parent,child.name)
                        plan = publish_definition_and_plan(project,parent_path=self.path,target=target,child=child,registry=self.registry,position=position)
                        self.owned_files[target]=sha256(target.read_bytes()).hexdigest()
                        self.converted[path]=target
                    instance = apply_canonical_parent_instance_creation(project,plan)
                    objects[local]=instance.instance_id
            elif op=='EXTRACT_SUBBLUEPRINT':
                local = edit['local_ref']
                if local in objects:
                    raise ValueError('NLBA_LOCAL_REF_DUPLICATE')
                extracted = extract_selected_graph_to_subblueprint(
                    project, parent_path=self.path, registry=self.registry,
                    selected_node_ids=[real(item) for item in edit['selected_refs']],
                    request=SelectedGraphSubBlueprintRequest(
                        module_id=edit['module_id'], display_name=edit['display_name'],
                    ),
                )
                self.owned_files[extracted.child_path] = sha256(extracted.child_path.read_bytes()).hexdigest()
                project = extracted.parent_candidate
                objects = {ref:node_id for ref,node_id in objects.items()
                    if node_id not in extracted.selected_node_ids}
                objects[local] = extracted.parent_plan.instance.instance_id
            elif op=='BIND_GAME_CONTROL_PROFILE':
                record_id = resources.get(edit['resource_ref'])
                record = next((item for item in project.resources if item.id == record_id), None)
                if record is None or record.resource_type != 'game_control_profile':
                    raise ValueError('NLBA_GAME_CONTROL_RESOURCE_NOT_DECLARED')
                dst = real(edit['dst_ref'])
                source_spec = self.registry.get('resource.game_control_profile')
                source_port = next(p for p in source_spec.outputs
                    if p.layer == 'resource' and p.name == 'game_control_profile')
                dest_port = next((p for p in self._ports(project,dst,'input')
                    if p.name == 'game_control_profile' and p.layer == 'resource'),None)
                if dest_port is None or not validate_new_authoring_connection(source_port,dest_port).ok:
                    raise ValueError('NLBA_GAME_CONTROL_PORT_INCOMPATIBLE')
                if not input_port_accepts_multiple_edges(dest_port) and any(
                    e.enabled and e.dst_node == dst and e.dst_port == dest_port.name for e in project.edges
                ):
                    raise ValueError('NLBA_DESTINATION_OCCUPIED')
                provider_node = next((n for n in project.nodes
                    if n.enabled and n.spec == source_spec.spec_id
                    and n.params.get('resource_id') == record.id),None)
                if provider_node is None:
                    provider_node = BlueprintV2Node(
                        'nlba_'+uuid4().hex,source_spec.spec_id,source_spec.label,
                        Position(self.layout_origin[0],self.layout_origin[1]+200),
                        params={'resource_id':record.id},
                    )
                    project.nodes.append(provider_node)
                project.edges.append(BlueprintV2Edge(
                    'nlba_edge_'+uuid4().hex,'resource',provider_node.id,
                    source_port.name,dst,dest_port.name,
                ))
            elif op=='SET_PARAM':
                node=project.node_map().get(real(edit['object_ref']))
                if node is None:raise ValueError('NLBA_INSTANCE_PARAM_REQUIRES_EXPLICIT_OVERRIDE_EDITOR')
                self._parameter(node,edit['parameter'],edit['value'])
            elif op=='REMOVE_OBJECT':
                key=real(edit['object_ref'])
                project.nodes=[n for n in project.nodes if n.id!=key]
                project.subblueprint_instances=[i for i in project.subblueprint_instances if i.instance_id!=key]
                project.edges=[e for e in project.edges if key not in (e.src_node,e.dst_node)]
                objects={r:k for r,k in objects.items() if k!=key}
            elif op=='SET_ENTRY':project.entry_node=real(edit['object_ref'])
            elif op in {'CONNECT','DISCONNECT'}:
                src,dst=real(edit['src_ref']),real(edit['dst_ref'])
                matches=[e for e in project.edges if e.enabled and (e.kind,e.src_node,e.src_port,e.dst_node,e.dst_port)==(edit['kind'],src,edit['src_port'],dst,edit['dst_port'])]
                if op=='DISCONNECT':
                    if len(matches)!=1:raise ValueError('NLBA_EXACT_EDGE_NOT_FOUND')
                    project.edges.remove(matches[0]);continue
                if matches:raise ValueError('NLBA_DUPLICATE_EDGE')
                p=next((p for p in self._ports(project,src,'output') if p.name==edit['src_port']),None)
                q=next((p for p in self._ports(project,dst,'input') if p.name==edit['dst_port']),None)
                if not p or not q or p.layer!=edit['kind'] or not validate_new_authoring_connection(p,q).ok:
                    raise ValueError('NLBA_PORT_INCOMPATIBLE')
                if not input_port_accepts_multiple_edges(q) and any(e.enabled and e.dst_node==dst and e.dst_port==q.name for e in project.edges):
                    raise ValueError('NLBA_DESTINATION_OCCUPIED')
                project.edges.append(BlueprintV2Edge('nlba_edge_'+uuid4().hex,edit['kind'],src,p.name,dst,q.name))
            elif op=='REUSE_EQUIVALENT_RESOURCES':project=reuse_equivalent_resources(project)
            elif op=='REBIND_POLICY':
                project=rebind_input_policy(project,target_id=resources[edit['target_ref']],remove_ids=[resources[r] for r in edit['remove_refs']],
                    selected_consumers=[real(r) for r in edit['consumers']],registry=self.registry,source_path=self.path)
            if len(project.nodes)+len(project.subblueprint_instances)>256 or len(project.edges)>512:
                raise ValueError('NLBA_TOTAL_GRAPH_BUDGET_EXCEEDED')
        return project

    def validate(self, project=None):
        candidate = project if project is not None else self.candidate
        report=validate_blueprint_authoring_document(candidate,self.registry,source_path=self.path)
        if not report.ok:return False,tuple(report.errors)
        try:
            compile_blueprint_authoring_preview(candidate,self.registry,source_path=self.path)
            return True,()
        except ValueError as exc:
            return False,(str(exc),)

    def accept_preview(self):
        self.check_current()
        if self.preview is None or self.preview.base_revision!=self.revision():
            raise ValueError('NLBA_PREVIEW_STALE_OR_MISSING')
        self.history=self.history[:self.cursor+1]+[deepcopy(self.preview.candidate)]
        self.cursor+=1;self.epoch+=1;self.preview=None

    def undo(self):
        self.check_current()
        if self.cursor:self.cursor-=1;self.epoch+=1;self.preview=None

    def redo(self):
        self.check_current()
        if self.cursor+1<len(self.history):self.cursor+=1;self.epoch+=1;self.preview=None

    def pending_extracted_module_paths(self):
        """Newly extracted children still referenced by the accepted candidate.

        The Project asset index is separate and may change only after an
        explicitly requested, successful normal parent save.
        """
        from automation_studio.selected_graph_subblueprint_authoring import (
            SELECTED_GRAPH_SUBBLUEPRINT_EXTRACTION_CONTRACT,
        )
        used = {
            (self.path.parent / item.path).resolve()
            for item in self.candidate.subblueprints if item.enabled
        }
        return tuple(sorted(
            path for path in self.owned_files
            if path in used and load_blueprint_v2(path).meta.get("authoring_contract")
                == SELECTED_GRAPH_SUBBLUEPRINT_EXTRACTION_CONTRACT
        ))

    def finish(self):
        self.check_current()
        if self.preview is not None:raise ValueError('NLBA_ACCEPT_PREVIEW_FIRST')
        ok,diagnostics=self.validate()
        if not ok:raise ValueError('NLBA_DRAFT_NOT_COMPILED:'+';'.join(map(str,diagnostics))[:1800])
        used={(self.path.parent/ref.path).resolve() for ref in self.candidate.subblueprints}
        self._cleanup(set(self.owned_files)-used)
        self.owned_files.clear()
        return deepcopy(self.candidate)

    def discard_preview(self):
        self.preview=None
        used={(self.path.parent/ref.path).resolve() for document in self.history for ref in document.subblueprints}
        self._cleanup(set(self.owned_files)-used)

    def accept_resource_editor(self, candidate, expected_revision):
        """Existing Qt resource editor, separate from untrusted model proposals."""
        self.check_current()
        if self.preview is not None or self.revision()!=expected_revision:
            raise ValueError('NLBA_RESOURCE_EDITOR_PREVIEW_STALE')
        inspect_composition_resources(candidate,self.registry,self.path)
        self.history=self.history[:self.cursor+1]+[deepcopy(candidate)]
        self.cursor+=1;self.epoch+=1

    def _cleanup(self, paths):
        for path in paths:
            expected=self.owned_files.get(path)
            if expected and path.is_file():
                try:
                    if sha256(path.read_bytes()).hexdigest()==expected:path.unlink()
                    else:self.cleanup_preserved_files.append(str(path))
                except OSError:self.cleanup_preserved_files.append(str(path))
            self.owned_files.pop(path,None)

    def close(self):
        self.cancelled.set()
        self._cleanup(list(self.owned_files))
