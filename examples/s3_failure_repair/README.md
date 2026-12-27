# S3：普通 Workbench 无输入失败修订

样例：`parse_integer.blueprint_v2.json`。

任务是把已有文本 `" 42 "` 解析为整数 `42`，不得使用默认值替代解析。
原样例包含一个错误解析参数。失败来自实际数据节点，不是预制 Run Receipt。
校验还会检查结果类型和 `used_default`，不能只把日志改成“成功”。

全部节点均为现有纯数据、变量、逻辑和终态节点；不绑定窗口，不需要打开任何
外部应用，不调用输入、Capture、Observer 或模拟世界。执行仍走普通 Canonical
Service → 标准 Compiler → 唯一 Runner。这个样例的效果状态始终是
UNVERIFIED；数据 FAILED / completed 不构成物理效果验证或技能入库资格。

## 最少操作

1. 更新后重新打开普通Workbench以载入新配置界面。若 Resident 已停止，在 Home 正常启动；真实模型
   调用依赖既有 DeviceHealth 准入。保持“输入实测”关闭。
2. Workbench 的“文件 → 打开蓝图”选择
   `<path-to-koyori>\examples\s3_failure_repair\parse_integer.blueprint_v2.json`。
   直接点击普通“▶ 运行”，不要选择结构自检。预期 Run FAILED，错误为
   `DATA_TASK_FAILED`，原因为解析节点 `DATA_PARSE_INVALID`，效果 UNVERIFIED。
3. 在同一 Workbench 会话进入“调试中心 → 错误 → 失败修订”，点“Brain Provider 配置…”。
   选 `provider.deepseek.api / deepseek-v4-pro`，在隐藏输入框粘贴自己的Key，点
   “保存 / 更新密钥”→“测试连接”→“使用所选 Provider / 模型”。凭据保存在当前用户
   Windows Credential Manager，后续只显示状态，不回填密钥；同处可以更新或删除。
   默认内置列表为 `<path-to-koyori>\config\s3_brain_provider_registry.json`。
   如当前加载了旧的自定义列表，可通过原“Provider 注册表…”按钮选择该现成文件，
   不需要编辑JSON或设置系统环境变量。Ollama仍可选择，且无需密钥。
4. 目标填写：

   > 将现有源文本按原任务解析为整数42，不得使用默认值；保持原始输入、校验目标和失败分支。提出最小合法修订，效果只能由新 Run 判断。

   确认目标与节点参数不含私密内容后，勾选“允许本次安全投影发送至 DeepSeek 官方 API”，
   再点击“请求 Brain 修订”。每次提案重新授权，不自动上传历史/Memory/完整蓝图。
   查看实际 Typed Edit、前后身份和编译结果。
   改写原始文本、放宽校验、绕过失败分支或无关改动都可以直接点“拒绝候选”。
   空提案、超时和非法 Patch 如实显示失败，不会自动换模型或答案。
5. 对自己认可的候选，点“接受当前候选用于干运行”，再点
   “重新验证（无物理输入）”。原文件不会被覆盖，候选有独立路径和新 Run ID。
   正确数据结果应为解析值 `42`、类型 `integer`、`used_default=false`、
   `check.result=true`，Run completed；效果仍应为 UNVERIFIED。
   在既有运行闭环/节点输出中看数据，在修订面板看新旧回执。

批准仅允许精确候选进行干运行测试；不批准技能入库，不产生真实输入授权。
拒绝、过期或文档/文件身份改变时，应拒绝旧候选测试；重新请求提案即可，
不要手工修改审阅 JSON。退出会话后的历史 Journal 不能代替原 Outcome。

连接测试只验证官方端点 `/models` 的连接、认证和所选模型可用性，不上传蓝图或生成修订。
401表示认证失败；429表示限流；超时/无凭据/健康准入不可用均如实显示，不自动重试或换模型。
模型生成使用官方Chat Completions的JSON Output，Worker先校验Typed Edit结构，之后仍由
原Validator/Compiler验证；JSON合法不等于修订正确。
官方接口：[模型与调用](https://api-docs.deepseek.com/)、[JSON Output](https://api-docs.deepseek.com/guides/json_mode/)。

## 已有证据及范围

2026-11-08：普通 Qt 类与默认产品 Service 的隔离回归，没有 monkeypatch、
Recording I/O 注入或替代执行器。原样例失败，单独修正参数后的数据任务通过。
一次真实 Qwen 提案也使原失败 Run `run_b0b3c970f711` 的独立候选
`run_e2f30f825f84` 完成上述数据校验。模型还改动了未使用的 `default_value`；
这不是理想的最小提案，不隐去该改动，也不保证下一次模型响应相同。

实际请求、响应、Patch、审阅记录和新旧回执保存在
`runs/pytest-s3-saved-model-20261108-a/test_real_model_repairs_saved_0/`。
其中批准由自动化测试明确作出，不冒充真实用户批准。
用户已报告 S3 UI 入口冒烟通过；本样例的人工点击验收仍待用户完成。
未执行物理 Live；不授予 S3 SEALED，不重跑 S1/S2，不启动 S4。

用户随后实际运行 `run_18ad74f135b2` 得到正式FAILED / UNVERIFIED；Qwen提案为
`BA_AUTHORING_TYPED_EDIT_NO_PROGRESS`，没有候选或新版本运行，原件保留。
DeepSeek首次接入轮次：无密钥协议、Windows独立临时凭据及Qt配置测试通过；当时进程环境和
对应Credential Manager目标均未配置真实Key，该轮未发起真实DeepSeek API请求。

2026-11-08连接复验：使用用户已保存Key，经正式Host/Worker只读请求`/models`，最终在
10.358秒收到HTTP 200，API实际返回`deepseek-flash`、`deepseek-v4-pro`，结束后无活动Worker。
原8秒Host预算会提前杀掉请求：Windows系统代理的urllib bypass匹配会进行反向DNS查询，
独立测量该查询耗时9.359秒；没有代理环境变量丢失证据，不改系统代理/DNS或白名单。

连接测试现为30秒Host总预算、内部HTTP I/O超时参数25秒，保留终止/取消及真实错误；其他Brain请求的
预算不变。底层DNS/代理解析不等同于HTTP I/O计时，仍由Host到期终止。诊断显示健康准入、凭据/环境、启动、HTTPS打开、响应读取和回执返回阶段，
不包含Key、HTTP头或原始响应体。若Resident已停止，将明确显示健康准入失败、尚未发HTTP。
无需重新录Key：重开Workbench→原“Brain Provider 配置…”→“测试连接”，等待本次结果即可。

模型列表标记区分“已注册但未验证”“API /models 返回可用”“API /models 返回不可用”。
只有成功读取HTTP 200目录才更新结果；401、429、网络错误及超时不能证明模型不存在。
标记只对应本会话最近测试，不自动注册/改名/选用模型，不授予生成、执行或入库权限。
更新凭据、重新测试失败或重开Host后恢复未验证；模型ID保持不变。

连接实证在`runs/deepseek-connection-20261108/verified-formal-resident-running.json`。
本轮没有请求Chat Completion，DeepSeek修订质量仍未验证，S3不SEALED。
