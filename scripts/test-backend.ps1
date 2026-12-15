<#
 Runs the backend test-suite against a DISPOSABLE database (qevn_test) inside the compose network and drops it afterwards.
 The live `qevn` database and every volume are never touched.
   .\scripts\test-backend.ps1                 # everything
   .\scripts\test-backend.ps1 -k chatbot -x   # extra pytest args
#>
param([Parameter(ValueFromRemainingArguments = $true)] [string[]] $PytestArgs)
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
$dbUrl = (docker compose exec -T api printenv DATABASE_URL).Trim() -replace '/qevn$', '/qevn_test'
docker compose exec -T db psql -U qevn -d postgres -c "DROP DATABASE IF EXISTS qevn_test" -c "CREATE DATABASE qevn_test" | Out-Null
$code = 1
try {
  docker compose run --rm --no-deps -T -e DATABASE_URL=$dbUrl -e MIGRATIONS_DIR=/db/migrations `
    -v "${PWD}/backend:/app" -v "${PWD}/db:/db:ro" -w /app api sh -c "pip install -q -r requirements.txt 2>&1 | tail -1; python -m app.migrate && python -m pytest -p no:cacheprovider -v $($PytestArgs -join ' ')"
  $code = $LASTEXITCODE
} finally {
  docker compose exec -T db psql -U qevn -d postgres -c "DROP DATABASE IF EXISTS qevn_test" | Out-Null
}
exit $code
