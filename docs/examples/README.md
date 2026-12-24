---
title: Examples
description: Example scripts demonstrating how to use the package
audience:
  - users
tags:
  - examples
  - getting-started
---

# Examples

This directory contains example scripts demonstrating how to use the package.

## Running Examples

Install the project and its tools:

```bash
doit install_dev
```

Then run any example:

```bash
uv run python examples/basic_usage.py
uv run python examples/advanced_usage.py
uv run python examples/cli_usage.py
```

The examples write temporary files into the directory you run them from. `tests/test_examples.py` runs
every script directly under `examples/` from a scratch directory and fails when one exits non-zero,
so an example that goes stale fails `doit code_test`.

The scripts use the skeleton's `greet`, `get_logger` and `setup_logging` and its `greet` command.
When you replace the skeleton modules, replace `examples/`, `docs/examples/` and `docs/usage/` too.

## Available Examples

### basic_usage.py

Uses `greet` and the logging helpers.

**What it covers:**
- Importing the package and printing its version
- Calling `greet` with and without a name
- Setting up console logging with `setup_logging` and `get_logger`

### advanced_usage.py

A small class that reads files, with JSON file logging.

**What it covers:**
- Logging to the console and to a JSON file
- Processing one file and a batch of files
- Skipping a file that fails, with a logged warning

### cli_usage.py

Runs the real `package-name` command with `subprocess`.

**What it covers:**
- `--help` and `--version`
- `greet` with and without `--name`
- An unknown option, which exits with status 2

### Add a Feature (End-to-End Walkthrough)

Narrative guide that walks through adding a hypothetical `farewell` feature from issue creation to merged PR.

**What it covers:**
- The full workflow: issue, branch, code, tests, docs, PR
- Core module and CLI subcommand patterns
- Thin-adapter pattern for CLI commands
- Architectural boundaries (runtime vs dev tooling)

See the [Add a Feature Walkthrough](add-a-feature.md) for the full guide.

### api/ (FastAPI Application)

Complete REST API example demonstrating FastAPI best practices.

**What it covers:**
- Application factory pattern
- Router organization
- Pydantic validation
- Dependency injection
- Error handling
- OpenAPI documentation

See the [API Development Guide](api.md) for detailed documentation.

**Running the API example:**

```bash
# Install FastAPI dependencies
uv add fastapi uvicorn[standard]

# Run the server
uvicorn examples.api.main:app --reload

# Visit http://localhost:8000/docs for Swagger UI
```

## Contributing Examples

Have an interesting use case? We'd love to add it!

1. Create a new `.py` file in this directory; it must exit 0, because `tests/test_examples.py` runs it
2. Add clear comments explaining what it does
3. Add it to this README
4. Submit a pull request
