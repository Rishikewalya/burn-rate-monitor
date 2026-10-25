import importlib


def resolve(registry, name):
    """Return a class by built-in name, or by 'package.module:ClassName' (the open hook)."""
    if name in registry:
        return registry[name]
    if ":" in name:
        module, attr = name.split(":", 1)
        return getattr(importlib.import_module(module), attr)
    raise ValueError("Unknown type %r. Built-ins: %s. Or use 'package.module:ClassName'."
                     % (name, sorted(registry)))
