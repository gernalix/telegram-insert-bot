"""DB-declared isolated async workflows; no per-workflow dispatcher edits."""

from __future__ import annotations

import importlib.util
import inspect
import sys
from pathlib import Path

from action_catalog import identifier


def resolve(handler, repo=None):
    if not handler.startswith("workflow:"):
        raise ValueError("Not a custom workflow handler")
    slug = identifier(handler.split(":", 1)[1])
    root = Path(repo or Path(__file__).resolve().parent)
    path = root / "workflows" / (slug + ".py")
    if (
        path.is_symlink()
        or not path.is_file()
        or path.resolve().parent != (root / "workflows").resolve()
    ):
        raise ValueError("Workflow module missing or outside workflows directory")
    spec = importlib.util.spec_from_file_location("tib_workflow_" + slug, path)
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(spec.name)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        if previous is None:
            sys.modules.pop(spec.name, None)
        else:
            sys.modules[spec.name] = previous
        raise ValueError(
            "Workflow module " + slug + " failed to load: " + type(exc).__name__
        ) from None
    if not inspect.iscoroutinefunction(getattr(module, "begin", None)):
        raise ValueError("Workflow must define async begin(chat_id, context, action)")
    for name in ("text", "callback"):
        fn = getattr(module, name, None)
        if fn is not None and not inspect.iscoroutinefunction(fn):
            raise ValueError("Workflow hooks must be async")
    return module


def custom(action):
    return str(action.get("handler", "")).startswith("workflow:")


async def dispatch(action, chat_id, context, *, event="begin", update=None, payload=None):
    from telegram.ext import ConversationHandler

    module = resolve(action["handler"])
    hook = getattr(module, event, None)
    if hook is None:
        raise ValueError("Workflow does not support " + event)
    if event == "begin":
        context.user_data.pop("pending", None)
        context.user_data["custom_workflow"] = action["id"]
        result = await hook(chat_id, context, action)
    else:
        result = (
            await hook(update, context, action)
            if event == "text"
            else await hook(update, context, action, payload)
        )
    if result is None or result == ConversationHandler.END:
        context.user_data.pop("custom_workflow", None)
        return ConversationHandler.END
    return result
