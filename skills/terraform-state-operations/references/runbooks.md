# State runbooks

## Back up and restore

```bash
terraform state pull > backup-$(date +%Y%m%d-%H%M%S).tfstate   # any backend
```

Restore (only with the user's go-ahead, nobody else applying):

```bash
terraform state push backup-20261128-1015.tfstate    # refuses if serial/lineage conflict
```

Better restores come from the backend's own history:

- S3: enable bucket versioning on the state bucket; restore an older object version.
- GCS: enable object versioning; copy the older generation back.
- Azure Blob: enable blob versioning or soft delete.
- HCP Terraform / Terraform Enterprise: state versions in the workspace UI or API.

## State lock

`Error acquiring the state lock` shows the lock ID, who and when.

1. Check whether that run is still active (CI job, a colleague's terminal). If yes, wait.
2. If the process is gone (cancelled job, crashed laptop), and only then:
   `terraform force-unlock LOCK_ID` - after telling the user what it does.
3. S3 backend: Terraform 1.10+ can lock with a lock file in the bucket
   (`use_lockfile = true`); DynamoDB-based locking is deprecated in recent versions.
   Check the S3 backend documentation for the version in use.

Never use `-lock=false` for routine work.

## Failed or interrupted apply

- Terraform writes state as it goes; a partial apply leaves real changes recorded.
  Run `terraform plan` to see what remains, fix the error, apply again.
- If state could not be saved, Terraform writes `errored.tfstate` in the working
  directory: `terraform state push errored.tfstate` after a backup of the remote state.

## Split a state (move resources to another root module)

1. Back up both states.
2. In the **target** configuration: add the resource blocks and `import` blocks; plan
   (expect only imports, no changes); apply.
3. In the **source** configuration: delete the resource blocks, add `removed` blocks with
   `destroy = false`; plan (expect "will no longer be managed", no destroys); apply.
4. Replace references between the two with `terraform_remote_state` or, better,
   explicit inputs (data sources, SSM parameters, variables).

Fallback for old versions: `terraform state mv -state=src.tfstate -state-out=dst.tfstate ADDR ADDR`
on pulled copies, then push both - error-prone; prefer the block-based steps.

## Workspaces vs separate states

CLI workspaces share one backend config and one code version. Use separate root
modules (directories) per environment when environments differ in shape or need
different credentials; keep workspaces for identical short-lived copies.
