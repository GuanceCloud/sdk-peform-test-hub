# Documentation Index

Start here for maintained engineering guidance. Documents are grouped by purpose
and platform; maintained documentation is written in English. Current build/run
commands remain in each project's README.

## Reading paths

| Task | Read |
| --- | --- |
| Understand the repository and project status | [Repository overview](../README.md) |
| Change test parameters, measurements or reports | [Performance project standard](standards/performance-project-standard.md) |
| Implement serial native testing on one existing device | [Single-device test workflow](standards/single-device-test-workflow.md) (design; see implementation gaps) |
| Add a platform/framework host | [Onboarding template](templates/new-performance-project-template.md) |
| Check iOS/Cocos standard adoption and remaining work | [Adoption record](adoption/ios-cocos-standard-adoption.md) |
| Build or run Android | [Android guide](../android/README.md), [detailed operation guide](android/performance-test-app-operation-guide.md) |
| Review Android product/test scope | [Android target](android/performance-test-app-target.md) |
| Build, run or export iOS results | [iOS guide](../ios/README.md) |
| Build, plan or run Cocos tests | [Cocos guide](../cocos/README.md) |
| Use the common CLI and configuration adapters | [Shared runner guide](../tools/perf/README.md) |

## Directory responsibilities

```text
docs/
├── README.md
├── standards/     # Repository-wide requirements
├── templates/     # Reusable onboarding templates
├── adoption/      # Maintained implementation/acceptance records
├── android/       # Android-specific product and detailed operation guidance
└── local/         # Ignored drafts, investigation, validation and handoff records
```

The maintained documents under `docs/` linked above, together with this index, are explicitly
tracked. The parent `/docs/` ignore rule remains in effect so new notes do not
enter Git accidentally. Use the lifecycle/staging rules in
[AGENTS.md](../AGENTS.md) when promoting a specific durable document.

Create only directories with real content. Platform setup/run/export instructions
stay in platform READMEs; do not duplicate those workflows under new empty iOS or
Cocos documentation folders. Cross-project adoption evidence belongs in
`adoption/`; new project onboarding records use `adoption/<project>-onboarding.md`.

## Current guidance and historical records

The standard defines the required contract. Platform/tool READMEs describe
implemented commands; adoption records state verified coverage and remaining
gaps. A planned feature or historical validation result does not establish current
support or physical-device performance acceptance.

Earlier measurement notes, iOS/Cocos implementation/design notes, parallel-load
validation and the iOS network handoff are retained under `local/<task>/`. Their
original languages and dated conclusions are preserved. A local inventory at
`docs/local/README.md` helps locate them in this checkout; it is intentionally not
required by any shared workflow. These records may contain obsolete defaults,
commit states, links to local artifacts or proposed actions. Read current guides
before reusing a historical command. Generated reports and raw results remain in
ignored `perf-results/`, outside this documentation tree.
