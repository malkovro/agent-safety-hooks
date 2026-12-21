## Heroku release inspection

Never run `heroku releases:info` in its default text form or with `--shell`/`-s`: both print the release's config vars (secrets) into tool output. For release metadata use:

    heroku releases:info <release> --app <app> --json | jq '{id, version, status, created_at, updated_at}'

Select only the metadata fields you need before the output reaches you. Stripping a Config vars section after the raw output has been produced does not count. A pre-execution hook refuses the unsafe forms; do not work around it (scripts, `eval`, variables).
