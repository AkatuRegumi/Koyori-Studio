# Automation Studio — YOLO Dataset & Training Workbench Future Plan

```text
STATUS=FUTURE_CANDIDATE
ACTIVE_ROADMAP=NOT_ACTIVE_ROADMAP
SCHEDULE=NOT_SCHEDULED
```

This document is a design reserve only. It does not allocate current version numbers and must not displace the Backend Plugin Contract, Output Backend Expansion, or other active Automation Studio core work.

## 1. Product position

The future training tool should be a small offline workbench for producing project-specific object-detection models, not a second general-purpose ML platform.

```text
Capture / import project screenshots
→ draw boxes and assign project classes
→ validate and split the dataset
→ launch an explicit bounded training job
→ inspect validation metrics and prediction previews
→ promote best model into a yolo_model project resource
```

The target use case is a small detector dedicated to one game, one UI family, or one Blueprint project.

## 2. Architecture boundary

Training must remain outside Blueprint v2 and RuntimePlan.

```text
Blueprint v2 / RuntimePlan / Runner v2
    consume a promoted yolo_model resource

DatasetProject / TrainingJobSpec / TrainingRunReport
    produce and validate model files offline
```

Permanent rules:

- no training node inside RuntimePlan;
- no training process owned by the game automation Runner;
- no model object, dataset image, or annotation embedded in Blueprint v2;
- no implicit model download;
- no hidden cloud upload;
- no automatic replacement of a stable model resource;
- promotion into the project model library is an explicit user action;
- training dependencies are optional and isolated from the minimal runtime environment.

## 3. Minimal v0 scope

### Dataset workspace

- create a dataset under the current project;
- import screenshots or capture bounded frames from a configured source;
- class list with stable numeric IDs;
- rectangle annotation editor;
- previous/next image navigation;
- unlabeled/empty-label review;
- duplicate and invalid-image checks;
- deterministic train/validation split;
- YOLO detection dataset export and generated dataset YAML.

### Training job

- choose an explicit local base model;
- epochs, image size, batch size, device, workers and seed;
- preview the exact command/config before launch;
- isolated subprocess with stdout/stderr capture;
- stop/cancel without killing Automation Studio;
- bounded run directory and reproducible job manifest;
- checkpoint and best-model discovery;
- no automatic resume unless explicitly requested.

### Validation and promotion

- record mAP, precision, recall and loss curves when available;
- run prediction previews on held-out project screenshots;
- show false positives and missed labels for review;
- compare a candidate model with the currently promoted model;
- copy/promote the selected artifact into the project model directory;
- create or update a `yolo_model` resource only after explicit confirmation;
- preserve the previous stable model for rollback.

## 4. Suggested data contracts

```text
DatasetProject v0
  dataset_id
  project_relative_root
  classes[]
  images[]
  annotations[]
  split_manifest
  validation_summary

TrainingJobSpec v0
  job_id
  dataset_id
  base_model_path
  task=detect
  epochs / imgsz / batch / device / workers / seed
  output_dir
  explicit_user_confirmation

TrainingRunReport v0
  job_id
  state
  started_at / finished_at
  command_manifest
  environment_manifest
  metrics
  checkpoints
  best_model_path
  errors[]

ModelPromotionRecord v0
  source_job_id
  source_model_path
  promoted_project_path
  target_resource_id
  previous_model_path
  validation_summary
```

## 5. Possible future delivery sequence

No version numbers are reserved. This sequence may be reconsidered only after the active Automation Studio core roadmap is complete enough to schedule it.

```text
Phase A  Training Workbench contracts and read-only dataset audit
Phase B  Screenshot import/capture and dataset workspace
Phase C  Rectangle annotation editor and class manager
Phase D  Dataset validation, split and YAML export
Phase E  Isolated local training subprocess
Phase F  Metrics, prediction preview and explicit model promotion
```

This sequence deliberately starts with dataset correctness. A convenient Train button is not useful until annotations, class IDs, splits and rollback are trustworthy.

current_baseline=V4.36.82
last_updated_version=V4.36.82
