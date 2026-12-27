"""Offline, inert audit viewer. No product API or execution control."""
from __future__ import annotations

import json


def render_readme(index: dict, graph: dict, prefix: str) -> str:
    c = index["coverage"]
    return f"""# Koyori Capability Map V2（当前工作区、离线只读）

打开 [index.html](index.html)：按领域折叠、搜索、选择功能查看依赖及证据。
[source_index.json](source_index.json) 保存逐文件符号、导入、声明、调用语法、哈希及覆盖边界；
[capability_graph.json](capability_graph.json) 保存功能、三类依赖、台账引用及独立状态；
[impact.json](impact.json) 保存可选的增量潜在影响；[map-manifest.json](map-manifest.json) 保存产物哈希。

## 重复执行

在仓库根目录运行（只写专用生成目录，不启动 Runtime）：

```powershell
.\\.venv\\Scripts\\python.exe -B -m dev_harness capability-map
```

比较改动前后：先把 `capability_graph.json` 复制到仓库外的临时文件，再修改获准修改的源码并运行：

```powershell
.\\.venv\\Scripts\\python.exe -B -m dev_harness capability-map --previous C:\\Temp\\before-capability-graph.json
```

不要把备份放在生成目录中。工具拒绝覆盖含其他文件的目录。默认目录为 `docs/generated/product_capability_map`；
也可 `--output` 指定一个全新的专用目录。完全相同的输入、注释、Git 状态、参数和 Python 环境产生逐字节相同的六份产物；
无时间戳、绝对根路径或运行进度。比较依据内容哈希和反向静态导入，只报告**可能受影响**，不等于运行回归。

## 本次覆盖

- HEAD：`{graph['provenance']['head']}`，基于当前 dirty/untracked 工作区，非仅 Git HEAD。
- 候选文件 {c['candidate_files']}，Python AST 成功 {c['python_ast_parsed']}，公开符号 {c['public_symbols']}。
- 功能 {len(graph['features'])}；解析/读取失败 {len(c['failures'])}；非 Python 仅文件级覆盖 {len(c['non_python_ast_uncovered'])}。
- 未分类产品文件 {len(c['unclassified_product_files'])}；无已记录运行链的功能 {len(c['features_without_recorded_runtime_chain'])}。
- 树深度：{c.get('maintenance',{}).get('max_feature_depth',0)}；父节点 {c.get('maintenance',{}).get('parent_nodes',0)}；独立叶节点 {c.get('maintenance',{}).get('leaf_nodes',0)}。
- 产品文件角色分类：`{json.dumps(c.get('maintenance',{}).get('product_classification_counts',{}),ensure_ascii=False,sort_keys=True)}`。
- NodeSpec 目录：`{index['declared_catalog']['status']}`；仅定义元数据，不枚举用户已安装技能。

## 事实与证据边界

1. 唯一可变的 P0 状态仍是 [KOYORI_PENDING_CLOSURE_LEDGER.md]({prefix}/docs/planning/KOYORI_PENDING_CLOSURE_LEDGER.md)。
   本产物带有来源行号与 SHA；原表变化后须重新生成，不自行保存或升级关闭状态。
2. 静态导入是 AST 事实；产品依赖是人工可审查的**源码导航注释**，不是已证明调用链；
   已记录运行关系必须匹配台账的证据标记，范围仅限所引用 Run，未重放或验证当前工作区。
3. 实现、接线、测试、实机、闭环五轴分开。源码可定位不等于功能完成；存在测试不等于 PASS；
   文档记载的实机结果不等于当前源码已复验。历史 inventory/key-source 文档不覆盖当前 P0 台账。
4. 文件 ID=仓库相对路径；符号 ID=相对路径+限定名+同名出现序号，重复定义保持歧义；
   功能 ID 来自 `dev_harness/capability_map_annotations.json`。移动/重命名文件或重排同名声明需人工审阅身份变化。
5. Python 含模块/类公开赋值、函数/类/方法、导入绑定及所有静态导入；公开性按非下划线命名判断，
   动态导出和 `import *` 展开保持 UNKNOWN；调用仅为非测试 Python 语法，
   不证明动态 dispatch、Qt signal/slot、跨进程或条件分支实际运行。原生/脚本只有文件哈希，无伪造的符号覆盖。
   `source_index.json` 的 `encoding.disk_tables` 声明列格式：`definitions` 不重复存储文件前缀和字段名，`symbols` 是其中的公开符号行索引；稳定 ID 仍按路径+限定名+序号精确重建。内存构建 API 保留展开结构。`call_sites` 使用 `[scope, expression, line]` 紧凑列格式，
   `call_resolution` 与调用行逐项对齐，通过共享符号/原因表保留目标和 UNKNOWN 原因，CLI 按需解码。全局 `encoding` 说明字段含义；压缩不改变任何事实或资格。
6. 扫描使用 `dev_harness.ast_index` 的共享只读解析/遍历；NodeSpec 元数据复用
   `automation_studio.capability_discovery.build_capability_catalog_snapshot` 与既有定义工厂；
   保存 Blueprint/manifest 仅做声明级读取，不加载、编译或批准资产，不枚举私人技能/Session/模型。
7. 环境、生成资产、私人状态、构建输出、历史快照及链接目录显式排除；排除目录不递归点数，数量 UNKNOWN。
   未纳入的文件扩展名计数、失败、未分类、无调用链证明及开放依赖均在 JSON/总览中保留。
   开放依赖路径沿源码导航注释计算，不证明某项独立能力在 Runtime 必然被该 P0 门阻断。
8. 此图不接入产品 Registry，不产生权限、Owner、准入或执行配置；UNKNOWN 不自动生成开发任务。

## 产品路径审阅

`chain_review` 为按需读取的源码审阅注释，不是运行探针。四类为独立管理/数据/投影能力（所审范围不需要Canonical Runner）、
源码链已连通、明确子范围的契约缺口、UNKNOWN。基础设施链即使不需要动作Runner，也可归入“源码链已连通”；分类不是总能力资格。
每条路径列入口/消费者、原Owner、关键调用/注入/注册/typed IPC、终点和证明限制。
V2 锚点保留原文件 SHA-256、审阅行和原语句，并可带精确限定符号、结构化 AST 语句路径、完整函数语义及名称绑定指纹。
只有唯一身份、语义、绑定及原语句均未变时，同文件的无关函数增删不会废弃该锚点；显示当前定位和原审阅行。
函数/目标绑定/条件导入/重复身份/语句位置变化严格失效。旧锚点仅在找到与原 SHA 完全相同的源码时迁移；无法取得原字节仍按原整文件门严格 UNKNOWN，绝不模糊恢复。
所有这些都是源码审阅资格，不证明动态分派或当前实机通过。
静态 import、直接调用、Qt callback、动态handler/provider注册、跨进程/HTTP及契约检查分开标记。

“未关联历史运行回执”仍保持原独立统计，绝不等同产品断线；源码连通不自动升级 tests/live/closure。
`shared_technical_dependencies` 只解释各P0门的共同基础/验收复用/独立技术缺口，状态仍回读唯一台账。
条件分支、纯投影、证据消费及关联关系不作为无条件依赖传播开放门。P0-02方案C和P0-03真实语义未过等原状态不变。

## 维护查询（轻量结果）

```powershell
.\\.venv\\Scripts\\python.exe -B -m dev_harness capability-query --feature blueprint.editor.subblueprint.create
.\\.venv\\Scripts\\python.exe -B -m dev_harness capability-query --file automation_studio/subblueprint_gateways.py --symbol lower_subblueprint_gateways --limit 12
.\\.venv\\Scripts\\python.exe -B -m dev_harness capability-query --file automation_studio/subblueprint_gateways.py --symbol lower_subblueprint_gateways --calls --limit 8
.\\.venv\\Scripts\\python.exe -B -m dev_harness capability-query --issue P0-04a
.\\.venv\\Scripts\\python.exe -B -m dev_harness capability-query --category UNKNOWN --limit 10
```

默认查询只读机器依赖图，不输出完整 AST。`--calls` 才在本机读取索引，且只打印选定文件/精确符号的有界调用行。
HTML 同样可从文件/符号/P0/现场问题进入；单击文件“查看影响”。直接功能归属、反向代码可能影响、注释依赖及适用测试分列，不能当作故障或必须全跑的测试清单。
所有未归属功能的文件仍可查角色、实际导入/静态调用邻接及 UNKNOWN 原因；角色已分类不等于功能归属已被证明。

## 两条贯通源码导航样本

- Blueprint：`blueprint.editor.subblueprint.create` → 正式接口/定义发布；补全并显式运行后，`blueprint.editor.subblueprint.lower` → 标准层级展开/网关消解 → `execution.compiler` → `execution.runner`。编辑不会自动运行；这些阶段由用户动作与原准入隔开。
- Observation / Training：`observation.owner.on_demand` 的 typed IPC → Host → 原 Observation Owner → 正式 Capture/FrameBus/Observer → 同帧 SceneState；Snapshot/训练分支看 `training.snapshot.freeze`、`training.worker.prepare`、`training.worker.run`，使用原 Snapshot / TrainingRunner，设计上不要求动作 Runner。

这里的实际符号均来自注释与通用解析器；工具不对样本名称作特殊处理。调用类型包括 AST import、可定位 callable 引用、Qt callback 语法、Registry/Provider 注入、IPC、条件路径和历史回执；运行断点和未能解析的分派保持分离。

## 文件角色与证据边界

Owner 锚点、产品静态依赖、显式兼容声明、现有 CLI 非产品工具目录的静态依赖、报告验证载体、开发支持及 UNKNOWN 分开。
兼容/工具类复用原 lazy export table、Command Manifest、Legacy Disposition 及源码引用；不导入或调用其目标。
报告载体的规则依据 SCHEMA/CONTRACT 与 run/validate/render/write 声明形状，证明限制单列，不证明从未被调用。
`v43xx`/candidate/hotfix 仅是原有名称提醒，不构成分类或退休依据。静态不可达、未归属、没有回执均不等于产品不存在、故障或应删除。
原 48 个 ID 保留；新增叶节点是独立操作，不按文件数量建能力。其输入/输出包括精确签名、Owner 与已审阅限制；未注解或未核实部分明确 UNKNOWN。父级实机/闭环不自动下传。

## 更新维护

先审查新源码在 `source_index.json` 中的身份及覆盖，再补注释中的领域、入口、Owner、用户入口、测试和台账证据标记。
证据引用找不到时保留 UNKNOWN，不通过模糊匹配补证。生成器不会更新唯一台账或现场问题表。
"""


def render_html(index: dict, graph: dict, impact: dict, prefix: str) -> str:
    # Embed only navigation data; the complete AST inventory stays in JSON.
    data = {"features": graph["features"], "coverage": graph["coverage"],
            "provenance": graph["provenance"], "impact": impact, "prefix": prefix,
            "edges": [e for e in graph["edges"] if e["kind"] != "static_import"],
            "files": [{k: r[k] for k in ("id", "path", "role", "status", "feature_ids", "sha256", "tracked", "worktree_modified")}
                      | {"symbols": len(r["symbols"]), "imports": len(r["imports"])} for r in index["files"]],
            "static_edges": [{"from": e["from"][5:], "to": e["to"][5:]} for e in graph["edges"] if e["kind"] == "static_import"],
            "catalog_status": index["declared_catalog"]["status"],
            "catalog_count": len(index["declared_catalog"].get("descriptors", [])),
            "documents": index["documents"]}
    data["historical_navigation"] = graph["historical_source_navigation"]
    data["static_associations"] = graph["static_navigation_associations"]
    data["catalog"] = index["declared_catalog"]
    data["chain_review_method"] = graph["chain_review_method"]
    data["shared_dependencies"] = graph["shared_technical_dependencies"]
    data['file_classifications'] = graph.get('file_classifications', {})
    data['symbol_navigation'] = graph.get('symbol_navigation', {})
    data['symbol_features'] = graph.get('symbol_features', {})
    data['call_navigation'] = graph.get('call_navigation', [])
    data['file_anchor_features'] = graph.get('file_anchor_features', {})
    data['dynamic_navigation'] = graph.get('dynamic_navigation', {})
    data['unresolved_calls_by_file'] = graph.get('unresolved_calls_by_file', {})
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    payload = payload.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return _HTML.replace("__MAP_DATA__", payload)


_HTML = r'''<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; connect-src 'none'">
<title>Koyori · Capability Map V2</title>
<style>
:root{font:15px/1.65 system-ui,sans-serif;color:#dce5ef;background:#101822;color-scheme:dark}
*{box-sizing:border-box}body{margin:0}header{padding:26px 30px 16px;border-bottom:1px solid #354451}
h1{font-size:25px;margin:0 0 8px}h2{font-size:20px}h3{font-size:16px}p{margin:7px 0}a{color:#9dd5ff;overflow-wrap:anywhere}
.muted{color:#a8b8c9}.notice{padding:12px 16px;background:#263240;border-left:4px solid #e2b569;margin:12px 0}
.layout{display:grid;grid-template-columns:310px minmax(0,1fr);gap:24px;padding:22px 30px}nav{position:sticky;top:12px;max-height:94vh;overflow:auto;align-self:start}
input,select,button{font:inherit;background:#192735;color:inherit;border:1px solid #647689;border-radius:5px;padding:7px;max-width:100%}
input{width:100%;margin:6px 0 16px}button{cursor:pointer}button:hover,a:hover{color:#fff;background:#31455a}
summary{cursor:pointer;font-weight:600;padding:8px 0}details{border-top:1px solid #344454;margin:5px 0;padding:0 5px}
.feature-link{display:block;padding:5px 9px;text-decoration:none;font-size:14px}.selected{background:#31455a;border-left:3px solid #9dd5ff}
.axes{display:grid;grid-template-columns:repeat(auto-fit,minmax(180px,1fr));gap:8px}.axis,.card{background:#1b2836;border:1px solid #3e5060;padding:10px;border-radius:6px}
.axis code{display:block;font-size:11px;overflow-wrap:anywhere;color:#e5c88e}code{overflow-wrap:anywhere}ul{padding-left:22px}li{margin:4px 0}
table{border-collapse:collapse;width:100%;font-size:13px}td,th{text-align:left;padding:8px;border-bottom:1px solid #354451;vertical-align:top;overflow-wrap:anywhere}
pre{white-space:pre-wrap;overflow-wrap:anywhere;font-size:12px;max-height:300px;overflow:auto;background:#121c27;padding:12px}svg{width:100%;min-width:560px}svg text{font:12px system-ui;fill:#dce5ef}
.graph{overflow:auto}.legend{font-size:13px}.legend span{margin-right:15px}.tag{font-size:12px;color:#e5c88e}.scroll{overflow:auto;max-height:520px}.path{font:12px ui-monospace,monospace}
@media(max-width:900px){.layout{grid-template-columns:1fr;padding:15px}nav{position:static;max-height:350px}header{padding:16px}}
</style>
<header><h1>Koyori · Capability Map V2</h1><p>分层功能树 · 代码反向影响 · 问题共享依赖 · 离线只读</p>
<p id="provenance" class="path muted"></p><div class="notice">唯一 P0 状态来自执行台账；源码、接线、测试、实机和闭环分轴展示。静态关系与历史回执不证明当前工作区运行通过。</div>
<a href="README.md">使用与覆盖边界</a> · <a href="source_index.json">完整机器索引</a> · <a href="capability_graph.json">机器依赖图</a> · <a href="impact.json">增量影响</a>
</header><div class="layout"><nav><label for="search">搜索功能 / ID / 源码路径</label><input id="search" placeholder="例如 window、技能、P0-03a"><div id="tree"></div>
<p><a href="#coverage">覆盖与开放缺口</a> · <a href="#files">文件导航</a></p></nav>
<main><section id="maintenance"><h2>维护查询</h2><p>功能入口与反向可能影响分开；符号要求精确限定名。P0 状态是生成时唯一台账的只读引用。</p>
<select id="query-mode"><option value="file">文件 → 可能影响</option><option value="symbol">文件 + 符号 → 可能影响</option><option value="issue">P0 / CEND → 共享基础</option><option value="category">文件分类</option></select>
<input id="query-key" list="query-files" placeholder="automation_studio/subblueprint_gateways.py 或 P0-04a"><datalist id="query-files"></datalist>
<input id="query-symbol" list="query-symbols" placeholder="精确函数/类，例如 lower_subblueprint_gateways"><datalist id="query-symbols"></datalist>
<button id="query-run">查询（只读）</button><pre id="query-result">选择文件或问题；不加载完整 AST。</pre></section>
<div id="feature"></div><section id="coverage"><h2>覆盖与开放缺口</h2><div id="coverage-body"></div></section>
<section id="files"><h2>逐文件导航</h2><p class="muted">所有候选文件均可检索；每页 100 项。符号、导入、调用位置和声明原文索引见 source_index.json。</p><input id="file-search" placeholder="文件路径 / 功能 ID"><div id="file-count"></div><div class="scroll"><table><thead><tr><th>路径</th><th>覆盖 / 身份</th><th>功能</th></tr></thead><tbody id="file-body"></tbody></table></div><button id="prev">上一页</button> <button id="next">下一页</button></section>
</main></div><script type="application/json" id="map-data">__MAP_DATA__</script>
<script>
'use strict';
const D=JSON.parse(document.getElementById('map-data').textContent),$=id=>document.getElementById(id);
const E=(tag,text,cls)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;if(cls)n.className=cls;return n};
function link(path,line){const a=E('a',path+(line?':'+line:''),'path');a.href=encodeURI(D.prefix+'/'+path)+(line?'#L'+line:'');return a}
function refs(parent,title,rows){parent.append(E('h3',title));const u=E('ul');for(const r of rows){const li=E('li');li.append(link(r.path,r.line),E('span',' · '+(r.symbol||'')+' ['+r.status+']'));u.append(li)}if(!rows.length)u.append(E('li','UNKNOWN：未登记来源锚点'));parent.append(u)}
function detail(parent,title,content){const box=E('details'),sum=E('summary',title);box.append(sum);content(box);parent.append(box)}
function pathParagraph(parent,path){const p=E('p');p.append(link(path));parent.append(p)}
const ids=new Map(D.features.map(f=>[f.id,f]));let selected=decodeURIComponent(location.hash.slice(1));if(!ids.has(selected))selected=D.features[0]?.id;
$('provenance').textContent='HEAD '+D.provenance.head+' · '+D.provenance.basis+' · input '+D.provenance.input_fingerprint;
function tree(){
 const q=$('search').value.toLowerCase(),root=$('tree');root.replaceChildren();
 const visible=new Set(D.features.filter(f=>JSON.stringify([f.id,f.title,f.files,f.authority_status]).toLowerCase().includes(q)).map(f=>f.id));
 const activeAncestors=new Set();let active=ids.get(selected);while(active){activeAncestors.add(active.id);active=ids.get(active.parent_id)}
 for(const id of [...visible]){let f=ids.get(id);while(f?.parent_id){visible.add(f.parent_id);f=ids.get(f.parent_id)}}
 function branch(f,parent){if(!visible.has(f.id))return;const children=D.features.filter(x=>x.parent_id===f.id);const a=E('a',f.title+' · '+f.id,'feature-link'+(selected===f.id?' selected':''));a.href='#'+f.id;a.onclick=()=>show(f.id);
 if(children.length){const box=E('details');box.open=!!q||activeAncestors.has(f.id);const summary=E('summary');summary.append(a);box.append(summary);for(const child of children)branch(child,box);parent.append(box)}else parent.append(a)}
 for(const domain of [...new Set(D.features.map(f=>f.domain))].sort()){const box=E('details');box.open=true;box.append(E('summary',domain));for(const f of D.features.filter(f=>f.domain===domain&&!f.parent_id))branch(f,box);root.append(box)}
}
function graph(parent,f){const edges=D.edges.filter(e=>e.from===f.id||e.to===f.id), neighbors=[...new Set(edges.flatMap(e=>[e.from,e.to]))].filter(id=>id!==f.id).sort();if(!neighbors.length){parent.append(E('p','UNKNOWN：没有登记产品依赖。'));return}
 const frame=E('div',undefined,'graph'),ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');svg.setAttribute('viewBox','0 0 810 '+Math.max(120,neighbors.length*54+20));
 function s(tag,attrs,text){const n=document.createElementNS(ns,tag);for(const [k,v]of Object.entries(attrs))n.setAttribute(k,v);if(text)n.textContent=text;svg.append(n);return n}
 const cy=Math.max(60,neighbors.length*27);s('rect',{x:5,y:cy-20,width:270,height:40,rx:6,fill:'#31455a'});s('text',{x:15,y:cy+5},f.id);
 neighbors.forEach((id,i)=>{const y=35+i*54,rs=edges.filter(e=>e.from===id||e.to===id),recorded=rs.some(e=>e.kind==='recorded_product_runtime_relation'&&e.verified_scope!=='UNPROVEN');s('line',{x1:275,y1:cy,x2:490,y2:y,stroke:recorded?'#82cfb0':'#e2b569','stroke-width':recorded?3:1,'stroke-dasharray':recorded?'':'6 4'});s('rect',{x:490,y:y-20,width:310,height:40,rx:6,fill:'#1b2836',stroke:'#647689'});const t=s('text',{x:500,y:y+5},id);t.style.cursor='pointer';t.onclick=()=>{location.hash=id;show(id)}});frame.append(svg);parent.append(frame)}
function show(id){const f=ids.get(id);if(!f)return;selected=id;tree();const p=$('feature');p.replaceChildren(E('h2',f.title),E('p',f.id+' · '+f.domain,'path'));if(f.scope)p.append(E('p',f.scope,'notice'));
 const axes=E('div',undefined,'axes'),names={implementation:'实现入口',wiring:'产品接线',tests:'测试',real_machine:'实机证据',closure:'最终闭环'};for(const[k,v]of Object.entries(f.states)){const box=E('div',undefined,'axis');box.append(E('strong',names[k]),E('code',v));axes.append(box)}p.append(axes);
 p.append(E('h3','当前阻断 / 验收范围（只读引用唯一台账）'));if(!f.authority_status.length)p.append(E('p','UNKNOWN：未关联 P0 行，不代表 CLOSED。'));for(const r of f.authority_status){const box=E('div',undefined,'card');box.append(link(r.path,r.line),E('p',r.id+' · '+r.raw_status),E('p',r.remaining_scope));p.append(box)}
 p.append(E('p','父能力：'+(f.parent_id||'领域根')+' · '+f.node_kind+' · 深度 '+f.depth,'tag'));p.append(E('p',f.operation_entry));detail(p,'输入 / 输出 / 契约及限制',b=>{b.append(E('pre',JSON.stringify(f.contract,null,2)));for(const limit of f.limitations||[])b.append(E('p',limit))});
 refs(p,'正式源码入口',f.entries);refs(p,'现有 Owner / 权威锚点（不注册新 Owner）',f.owners);refs(p,'用户入口源码（仅定位，不证明事件已接线）',f.user_entries);
 const review=f.chain_review||{};p.append(E('h3','本轮产品路径源码审阅'),E('p',(review.classification||'UNKNOWN')+' · Runner: '+(review.runner_requirement||'UNKNOWN'),'tag'),E('p',review.summary||'尚未审阅此路径'),E('p','终点：'+(review.terminal||'UNKNOWN')),E('p',review.proof_limits||'不证明当前运行通过','notice'));
 const steps=E('ol');for(const s of review.steps||[]){const li=E('li');li.append(link(s.path,s.line),E('span',' · '+s.kind+' · '+s.symbol),E('p',s.source_check,'tag'),E('code',s.statement));steps.append(li)}p.append(steps);
 const shared=D.shared_dependencies.filter(d=>d.features.includes(id));detail(p,'共享技术依赖 / 证据复用 · '+shared.length,b=>{for(const d of shared){b.append(E('h3',d.id),E('p',d.relationship_kind),E('p',d.summary));for(const r of d.authority_status)b.append(link(r.path,r.line),E('p',r.id+' · '+r.raw_status))}});
 p.append(E('h3','产品依赖与已记录运行关系'));p.append(E('p','虚线：审阅注释的预期依赖；实线：台账中存在匹配的历史 Run 引用。方向及证据如下表，均非当前 Runtime 探测。','legend'));graph(p,f);
 const ul=E('ul');for(const e of D.edges.filter(e=>e.from===id||e.to===id)){const li=E('li',e.from+' → '+e.to+' · '+e.kind+(e.dependency_scope?' · '+e.dependency_scope:'')+(e.condition?' · 条件：'+e.condition:''));if(e.proof?.path)li.append(E('span',' ['+e.verified_scope+'] '),link(e.proof.path,e.proof.line));else li.append(E('span',' · '+e.proof));ul.append(li)}p.append(ul);
 detail(p,'静态代码关系（导入不是调用）',b=>{const members=new Set(f.files);const list=D.static_edges.filter(e=>members.has(e.from)||members.has(e.to));b.append(E('p',list.length+' 条导入语句；只展示前 150 条，完整边在 capability_graph.json。'));for(const e of list.slice(0,150)){const row=E('p');row.append(link(e.from),E('span',' → '),link(e.to));b.append(row)}});
 detail(p,'可定位调用 / Qt 与 IPC 语法 / 未证明目标',b=>{const members=new Set(f.files);const calls=D.call_navigation.filter(e=>members.has(e.from)||members.has(e.to));b.append(E('p','AST callable 引用仅供导航，绝非运行派发证明；每文件对只显示前5处样本，完整位置可用CLI --calls。'));for(const row of calls.slice(0,80))b.append(E('pre',JSON.stringify(row,null,2)));for(const path of f.files){const unknown=D.unresolved_calls_by_file[path];if(unknown)b.append(link(path),E('pre',JSON.stringify(unknown,null,2)));for(const row of (D.dynamic_navigation[path]||[]).slice(0,12))b.append(link(path,row.line),E('pre',JSON.stringify(row,null,2)))}});
 detail(p,'验收证据引用 · '+f.evidence.length,b=>{if(!f.evidence.length)b.append(E('p','UNKNOWN：未登记可关联的实机证据。'));for(const e of f.evidence){b.append(link(e.path,e.line),E('p',e.status));b.append(E('pre',e.excerpt||'未匹配标记：'+e.markers.join(' / ')))}});
 detail(p,'测试入口 · '+f.test_files.length,b=>{b.append(E('p','仅引用源码，不在生成过程中执行；历史 focused 计数仅按证据原文引用。'));for(const path of f.test_files)pathParagraph(b,path)});
 detail(p,'当前源码成员 · '+f.files.length,b=>{for(const path of f.files)pathParagraph(b,path)});
 detail(p,'现场问题 · '+f.field_issues.length,b=>{for(const r of f.field_issues){b.append(link(r.path,r.line),E('p',r.raw_cells.join(' | ')))}})
}
function coverage(){const c=D.coverage,p=$('coverage-body');p.append(E('p',`${c.candidate_files} 个候选文件 · ${c.python_ast_parsed} Python AST · ${c.public_symbols} 公开符号 · ${D.features.length} 功能；NodeSpec ${D.catalog_status} (${D.catalog_count})`));p.append(E('p',JSON.stringify(c.roles),'path'));p.append(E('p','不声明完整运行覆盖。目录排除量 UNKNOWN；未分类不等于未实现。','notice'));detail(p,'声明目录的覆盖限制',b=>b.append(E('pre',JSON.stringify(c.declaration_coverage,null,2))));
 detail(p,'产品路径分类 · 全部节点 / 原未关联回执节点',b=>{b.append(E('pre',JSON.stringify(c.product_chain_review,null,2)));for(const f of D.features){const row=E('p'),a=E('a',f.id);a.href='#'+f.id;row.append(a,E('span',' · '+f.chain_review.classification+' · '+(f.chain_review.summary||'')));b.append(row)}b.append(E('pre',JSON.stringify(D.chain_review_method,null,2)))});
 detail(p,'共享技术依赖（不是新P0状态表）',b=>{for(const d of D.shared_dependencies){b.append(E('h3',d.id),E('p',d.relationship_kind),E('p',d.summary));for(const r of d.authority_status)b.append(link(r.path,r.line),E('p',r.id+' · '+r.raw_status))}});
 for(const[key,title]of Object.entries({failures:'解析 / 读取失败',non_python_ast_uncovered:'非 Python：只有文件级覆盖',excluded_ranges:'排除与未覆盖范围',unclassified_product_files:'未分类产品文件',missing_entry_or_owner_anchors:'缺失 / 歧义的入口锚点',features_without_recorded_runtime_chain:'未关联历史运行回执（不等于源码断线）',open_authority_dependencies:'直接关联的开放 P0 门',declared_open_dependency_paths:'沿导航依赖可达的开放门（不等于 Runtime 阻断证明）'})){const rows=c[key];detail(p,title+' · '+rows.length,b=>{for(const r of rows){if(typeof r==='string'){const n=E('p');n.append(r.includes('/')?link(r):E('code',r));b.append(n)}else b.append(E('pre',JSON.stringify(r,null,2)))}})}
 detail(p,'历史源码导航到当前文件 · '+D.historical_navigation.length,b=>{b.append(E('p','复用两份历史索引的源码指针；不继承其中的旧状态。'));for(const r of D.historical_navigation){const row=E('p');row.append(link(r.document,r.line),E('span',' → '+r.pointer+' · '+r.status+' '));for(const path of r.current_paths)row.append(link(path),E('span',' '));b.append(row)}});
 detail(p,'未分类文件的静态邻接导航 · '+Object.keys(D.static_associations).length,b=>{b.append(E('p','只有导入相邻关系，不确立所属 Owner、功能或运行接线。'));for(const[path,ids]of Object.entries(D.static_associations)){const row=E('p');row.append(link(path),E('span',' → '+ids.join(', ')));b.append(row)}});
 detail(p,'正式 NodeSpec 目录定义 · '+D.catalog_count,b=>{b.append(E('p',D.catalog_status+'；声明 runtime_mapping 不是执行证明，端口结构见 source_index.json。'));for(const d of D.catalog.descriptors||[]){const row=E('p',d.descriptor_id+' · '+d.display_name);const anchors=(D.catalog.source_anchors||[]).find(a=>a.descriptor_id===d.descriptor_id);for(const site of anchors?.sites||[])row.append(E('span',' '),link(site.path,site.line));b.append(row)}});
 detail(p,'增量影响（不代表功能失败）',b=>b.append(E('pre',JSON.stringify(D.impact,null,2))));detail(p,'来源文档完整性',b=>{for(const d of D.documents)b.append(link(d.path),E('p',d.status+' · '+(d.sha256||'UNKNOWN'),'path'))})}
let page=0;function files(){const q=$('file-search').value.toLowerCase(),rows=D.files.filter(r=>JSON.stringify([r.path,r.feature_ids,D.static_associations[r.path]]).toLowerCase().includes(q)),body=$('file-body');page=Math.max(0,Math.min(page,Math.ceil(rows.length/100)-1));body.replaceChildren();$('file-count').textContent=rows.length+' 项匹配 · 第 '+(page+1)+' 页';for(const r of rows.slice(page*100,page*100+100)){const tr=E('tr'),path=E('td');path.append(link(r.path),E('p',r.symbols+' 符号 / '+r.imports+' 导入','muted'));const inspect=E('button','查看影响');inspect.onclick=()=>{$('query-mode').value='file';$('query-key').value=r.path;maintenanceQuery();$('maintenance').scrollIntoView()};path.append(inspect);tr.append(path,E('td',r.status+' · '+r.role+' · '+(D.file_classifications[r.path]?.category||'UNKNOWN')+' · '+(r.tracked?'tracked':'untracked')+(r.worktree_modified?' / dirty':'')),E('td',r.feature_ids.join(', ')||'未分类'+(D.static_associations[r.path]?'；静态相邻 '+D.static_associations[r.path].join(', '):'')));body.append(tr)}$('prev').disabled=page===0;$('next').disabled=(page+1)*100>=rows.length}

function maintenanceResult(mode,key,symbol){
 if(mode==='category'){const rows=Object.entries(D.file_classifications).filter(([p,r])=>r.category===key);return {qualification:'CLASSIFICATION_NOT_RETIREMENT_OR_RUNTIME_PROOF',total:rows.length,files:rows.slice(0,40).map(([path,r])=>({path,...r}))}}
 if(mode==='issue'){const fs=D.features.filter(f=>[...f.authority_status,...f.field_issues].some(r=>r.id===key)),chosen=new Set(fs.map(f=>f.id)),counts={};for(const edge of D.edges)if(edge.kind==='product_dependency_declared'&&chosen.has(edge.from))counts[edge.to]=(counts[edge.to]||0)+1;return {qualification:'LEDGER_AND_FIELD_REFERENCE_ONLY',features:fs.map(f=>({id:f.id,owners:f.owners,authority:f.authority_status})),shared_dependencies:Object.entries(counts).filter(([k,n])=>n>1),reviewed_shared:D.shared_dependencies.filter(d=>d.authority_status.some(r=>r.id===key))}}
 const file=D.files.find(r=>r.path===key);if(!file)return {status:'FILE_NOT_INDEXED'};
 let direct=file.feature_ids,ownerScope=[];if(mode==='symbol'){const matches=(D.symbol_navigation[key]||[]).filter(r=>r[0]===symbol);if(matches.length!==1)return {status:'AMBIGUOUS_OR_MISSING_SYMBOL'};direct=D.symbol_features[key+'::'+symbol]||[];for(const[name,features]of Object.entries(D.symbol_features))if(name.startsWith(key+'::')&&symbol.startsWith(name.split('::')[1]+'.'))ownerScope.push(...features)}
 const seen=new Set([key]),queue=[key],reverse={};for(const e of [...D.static_edges,...D.call_navigation]){(reverse[e.to]??=new Set()).add(e.from)}while(queue.length){const name=queue.shift();for(const src of reverse[name]||[])if(!seen.has(src)){seen.add(src);queue.push(src)}}
 const anchors=mode==='symbol'?[]:(D.file_anchor_features[key]||[]),indirect=new Set(D.files.filter(r=>seen.has(r.path)&&r.path!==key).flatMap(r=>[...r.feature_ids,...(D.file_anchor_features[r.path]||[])])),related=new Set([...direct,...indirect,...ownerScope,...anchors]);let changed=true;while(changed){changed=false;for(const e of D.edges)if(e.kind==='product_dependency_declared'&&related.has(e.to)&&!related.has(e.from)){related.add(e.from);changed=true}}
 const features=D.features.filter(f=>related.has(f.id));return {status:'STATIC_POTENTIAL_IMPACT_NOT_RUNTIME_FAILURE',direct_features:direct,explicit_source_anchor_features:anchors.filter(id=>!direct.includes(id)),owner_scope_potential_features:[...new Set(ownerScope)].filter(id=>!direct.includes(id)).sort(),file_scope_potential_features:file.feature_ids,indirect_code_features:[...indirect].filter(id=>!direct.includes(id)).sort(),annotated_potential_features:[...related].filter(id=>!direct.includes(id)&&!indirect.has(id)).sort(),files_total:seen.size,files:[...seen].sort().slice(0,40),tests:[...new Set(features.flatMap(f=>f.test_files))].sort().slice(0,40),flows:features.map(f=>({id:f.id,entry:f.operation_entry})).slice(0,40),classification:D.file_classifications[key],direct_call_navigation:D.call_navigation.filter(e=>e.from===key||e.to===key).slice(0,40),dynamic_syntax_not_dispatch:(D.dynamic_navigation?.[key]||[]).slice(0,40),unresolved_call_reasons:D.unresolved_calls_by_file?.[key]||{}}
}
function maintenanceQuery(){const result=maintenanceResult($('query-mode').value,$('query-key').value.trim(),$('query-symbol').value.trim());$('query-result').textContent=JSON.stringify(result,null,2)}
$('query-run').onclick=maintenanceQuery;
$('query-key').oninput=()=>{const q=$('query-key').value.trim();$('query-files').replaceChildren();for(const f of D.files.filter(r=>r.path.includes(q)).slice(0,25)){const o=E('option');o.value=f.path;$('query-files').append(o)}$('query-symbols').replaceChildren();for(const s of D.symbol_navigation[q]||[]){const o=E('option');o.value=s[0];$('query-symbols').append(o)}};
$('search').oninput=tree;$('file-search').oninput=()=>{page=0;files()};$('prev').onclick=()=>{page--;files()};$('next').onclick=()=>{page++;files()};window.onhashchange=()=>{const id=decodeURIComponent(location.hash.slice(1));if(ids.has(id))show(id)};
tree();if(selected)show(selected);coverage();files();
</script></html>'''
