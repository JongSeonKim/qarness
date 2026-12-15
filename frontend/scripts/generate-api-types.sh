#!/usr/bin/env bash
set -o pipefail

uv run --directory .. --env-file backend/.env.example python -m backend.core.export_openapi |
  openapi-typescript --root-types --root-types-no-schema-prefix -o src/api/schema.gen.ts "$@"
