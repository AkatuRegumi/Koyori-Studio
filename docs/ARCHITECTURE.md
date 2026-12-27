# Architecture

```text
Blueprint v2
  editing protocol
  nodes / edges / resources / groups / watchers

NodeSpec
  node definition protocol
  ports / params / capabilities / role_tags / runtime mapping

RuntimePlan
  running protocol
  runtime nodes / exec edges / input bindings / resources / watchers

Minimal Runner
  smoke-test runner for V4.9.x
  simulated vision/input only

Runner v2
  future real execution backend
```

## Explicit separation

```text
Blueprint v2 does not know old PipelineProject.
RuntimePlan does not depend on old PipelineRunner.
NodeSpec does not contain legacy fallback.
Qt UI must only read/write Blueprint v2.
```

## Compile flow

```text
BlueprintV2Project
↓ validate by NodeSpec / PortSpec
RuntimePlan
↓ run by minimal runner now
Runner v2 later
```

## Resource flow

Resource nodes are exported into RuntimeResource records. Resource edges create RuntimeNode.input_bindings.

Example:

```text
TemplateResource.template -> TemplateMatch.template
```

becomes:

```text
RuntimeResource(id="template_login", resource_type="template_image")
RuntimeNode(id="probe_button", input_bindings={"template": ...})
```
