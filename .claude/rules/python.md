---
paths:
  - "**/*.py"
---

# Python conventions

- `pyproject.toml` configures Ruff, mypy and pytest, and all three must pass. No per-file config.
- No bare `# noqa` or `# type: ignore`: use the specific code and give the reason on the same
  line, e.g. `# type: ignore[arg-type]  # upstream stub is wrong, see issue 12`. No bare `Any`.
- Full type annotations on every signature, including `-> None`.
- Google-convention docstrings on every public module, class and function, with `Args:`,
  `Returns:` and `Raises:` where they apply. Private helpers start with `_`.
- Every package directory under `src/` has an `__init__.py`; without one it does not install.
- Error messages name the offending value: `f"window must be positive, got {window}"`.
- Tests: see the `testing` skill.

## Every module has a `main()`

Every module except `__init__.py` and the tests ends with a `main()` behind an
`if __name__ == "__main__":` guard. In a library module it is a showcase, not a test: a worked
example that a reader can run with `python -m <package>.<module>`, follow from the output, and
edit in place. In a script it is the entry point.

```python
def main() -> None:
    """Showcase this module's functionality."""
    samples = [1, 2, 3, 4]
    fill = "forward"  # "forward", "backward", "none"

    means = rolling_mean(samples, fill)

    print(f"rolling mean, {fill} fill: {means}")
```

- Three phases separated by blank lines: inputs, call, output. One named variable per argument,
  no literals inside the call, and a name for the result.
- An argument that takes a fixed set of values lists them in a comment on the same line.
- Two or three cases: the normal one first, then one that teaches something. Label each print.
- No assertions.

`python -m` prints a `RuntimeWarning` about `sys.modules` for a module that `__init__.py`
re-exports. That is expected; leave the re-export.
