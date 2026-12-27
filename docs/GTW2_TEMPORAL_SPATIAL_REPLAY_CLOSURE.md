# GTW2 动态空间教学与 Replay 性能闭环

基线：`031ea287d2a745237c9fbf348a7230d08119416a`。
开发分支：`codex/gtw2-temporal-spatial-teaching-closure`。
状态：SOURCE / FOCUSED PASS；Windows USER-LIVE PENDING。

## 正式链路

已有 Gameplay → ReplayReviewSession → VideoDecoder / AnnotationProjectStore →
已验证的离线帧 → 攻略教学 Inspector → 原 Store CAS 事务。
没有新 Capture、Runner、Dataset Store 或动作执行路径。视频位置不代表
Runtime freshness，教学区域不代表按键、实时 ActionTarget 或成功后验。

`GameplayTeachingRecord.spatial_keyframes` 是可选扩展；每个关键帧保存真实
Frame ID、视频 PTS（图片序列明确为无视频 PTS）、玩家／危险角色、矩形／
椭圆、屏幕像素几何、人工／跟踪来源及逐帧复核状态。Store 在原事务内复证
录像 fingerprint、区间、顺序、边界及真实视频 index 的 PTS。跟踪建议还绑定
已复核人工起点的完整性 hash；修改起点撤销其建议，中间帧修正／拒绝会撤销
原轨迹的未审核后续建议，可从新的人工关键帧重新提出建议。hash 不是信任签名。
无扩展的历史记录保留原序列化字段与单帧行为，不重写旧录像或标签。

复用 Layer5D OpenCvTemplateTracker 的算法，新增有界 frame-loader 接口。
教学不调用它的 YOLO commit，所有建议仍是 pending。默认最多前推30帧，
UI 上限300帧，一条教学上限1000个空间关键帧。低置信度、无纹理、位置突变、
边缘或尺寸变化停止建议；遮挡之后只能从新的人工复核起点继续。
按需视频解码，不导出整段 BMP/PNG。后台跟踪和 Qt 取帧共享该 ReplaySession
的同一个 VideoDecoder / RGB 缓存，不另开教学解码器或采集会话。

未覆盖的中间帧可在两个人工已复核端点间显示虚线插值；视频按真实 PTS
插值，图片序列仅按索引。明确标为“未观察／未复核”，不保存为关键帧，
不外推，拒绝／待审核关键帧中断插值。相对几何只消费同帧、同 PTS 的两类
人工已复核区域。矩形交集是精确计算；椭圆交集面积是128顶点内接多边形估计，
无法据其证明不相交的边界返回 UNKNOWN。相对偏移变化仅是屏幕事实，
不推断世界运动、有效输入或玩家成功逃离。

GTW3 继续读取 Store 保存记录并重新核验来源，保留各空间关键帧原始采集
Frame ID／发布序列／时间证据。候选审核显示历史静态框的跨帧缺口，以及
教学轨迹尚不能绑定实时 Observer／ActionTarget 的限制；既有无坐标语义
动作编译与 GTW4 正式试跑权限不变。

## Replay 性能

VideoDecoder 以源根目录、sequence、媒体／index SHA、WindowTarget 来源和
尺寸身份绑定 LRU；按 RGB 实际字节数淘汰。UI 可选128或256 MiB。不缓存
整段视频；seek 过程中只保留至多3个邻近解码面。缓存命中仍检查媒体和 index
的文件身份，变更就撤销；初次仍复核完整 SHA，严格对齐实际编码 PTS。
旧 bytes 接口兼容保留，Gameplay 和跟踪直接使用 RGB，不经过 BMP 二次解码。

每个 ReplaySession 一个后台呈现解码 worker，待办容量一，25ms合并拖动，
松开立即提交最新位置；在 codec 帧间取消旧请求。结果绑定请求 generation、
Dataset、Project hash、Frame ID 和 source key。等待期间隐藏旧像素并禁用
框选／复核；迟到结果不能覆盖新位置。来源切换与离开 Replay 撤销任务、
关闭解码器并清空缓存。健康状态来自既有 DeviceHealthBodyService 只读身体
投影：HEALTHY 才允许静止120ms后预读至多2个邻帧；ELEVATED 或未知 Resident
健康限制至32 MiB且不预读；HOT/CRITICAL/COOLDOWN清缓存、停止昂贵 miss。
无 Resident 的离线阅读保留显式缓存预算、单解码线程且不预读，不伪称健康准入。

Canvas 复用同一个 pixmap item，尺寸未变不重复 fit；只更新当前帧叠层。
Dataset manifest 未变时不重复加载，改变时仍重新核验。教学记录列表和三轨
底图按来源／revision重建，游标单独移动，空间关键帧列表也复用现有 item。
原视频、标签、并发编辑 CAS、Project 资源关联与运行权限没有放宽。

## 离线实测（不等于 Windows 游戏体验）

2026-10-12，两组生产 CompressedVideoWriter / PyAV H.264 文件的取帧测量。
缓存淘汰测试使用16 MiB以主动触发淘汰；产品默认128 MiB。

| 指标 | 1280×720 / 80帧 | 1600×900 / 120帧 |
|---|---:|---:|
| 首次跳转 | 5.356ms | 6.784ms |
| 相同帧第二次 | 0.084ms | 0.094ms |
| 第二次新增解码 / seek | 0 / 0 | 0 / 0 |
| 前进／后退均值 / P95 | 1.325 / 5.044ms | 2.449 / 5.504ms |
| 此轮实际解码帧 / seek | 39 / 6 | 32 / 10 |
| 缓存峰值 | 16,588,800 bytes | 12,960,000 bytes |
| 淘汰 | 25 | 28 |

完整三轨教学存在的 Qt 快拖测试：30次选择合并到最新帧；使用可控阻塞
包围真实取帧调用来验证迟到取消，不伪造像素。Qt事件间隔P95分别13.870ms、
21.091ms，最大29.549ms、28.206ms；实际解码4／5帧，seek各1次。旧请求未
展示，重复访问未增加解码或seek；列表和pixmap item保持同一对象。另验证
媒体替换、来源切换清空、健康预算降级与至多2帧预读。这些短片、离线Qt
结果不能外推为1～10分钟DNF录像的实机性能承诺。

## Windows 一次验收

1. 最新 checkout 启动 Koyori → Gameplay → Replay，打开现有已保存录像，
   开启攻略教学。先反复拖动同一区域，观察第二次访问速度及缓存命中状态。
2. 选择已有危险事件（例如282～321帧），选择“危险区域”及矩形／椭圆，
   在起点拖框，点“复核当前帧区域”。可在中间／终点继续拖框修正。
3. 从已复核起点提出跟踪建议，选取足够但有界的帧数。逐项点击关键帧，
   检查真实画面，重画错误建议，逐帧复核或拒绝；遮挡处补新人工起点。
4. 同帧切到“玩家区域”补框并复核，查看相对位置／交集及变化。虚线插值
   只是预览，不能代替看过真实画面。
5. 保存教学，关闭重开，拖到起点／中间／终点及区间外；检查椭圆和玩家／
   危险角色随真实帧变化，区间外不残留首帧静态框。切换另一录像复核来源隔离。
6. GTW3创建候选检查空间证据与能力缺口。它不会据轨迹自动闪避或批准成功。

统一 focused：`tools/run_gtw2_temporal_spatial_replay_focused_keep_open.bat`。
本机统一40文件 gate：1016 passed in 426.79s；py_compile 13 files PASS；
Architecture Guard 0 errors / 0 warnings；diff check PASS；BAT 4/4 PASS、exit 0。
随后最终界面审核补强了中间修正后重锚的建议撤销、失效来源的框选禁用，
直接受影响的4文件补跑101 passed in 42.82s；最终源码重新compile 13文件、
Architecture Guard 0/0，并检查staged diff。VF2历史断言保留，仅等待真实异步
回放结果再断言；没有skip/xfail或伪造像素。两个新增文件共45项。
Windows 验收仍待用户完成；未启动真实输入、Full Regression或Astra。
