# work_items (planned)

Future ZeroClaw tools for pulling and triaging work items across internal
systems (FKAA, Cogsdale, etc.).

Not yet implemented. Each tool added here follows the standard layout:

    work_items/<source>/
        manifest.yaml
        executor.py        # subclass of tools.base.BaseTool
        requirements.txt

Register new tools in the root `tool_registry.yaml`.
