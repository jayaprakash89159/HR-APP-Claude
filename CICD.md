# WorkSphere HR — CI/CD (GitHub Actions → AWS EC2)

Workflow: `.github/workflows/ci-cd.yml`

| When | What runs |
|---|---|
| Any push or pull request | **Tests**: `manage.py check` and the full test suite (SQLite, `worksphere.settings_ci`). **Docker build**: the production image builds. |
| Push to the deploy branch (default `readiness/day1-blockers`), or **Actions → CI/CD → Run workflow** | Both jobs above, then **Deploy to EC2** — only if both pass. |

Deploy (`scripts/deploy_ec2.sh`, run on the server over SSH):

1. backs up the database to `~/backups/predeploy_<date>_<old-commit>.dump` (kept 14 days);
2. checks out the exact commit that was tested;
3. rebuilds and restarts the containers (migrations run on start);
4. health-checks `/health/`. If it fails, the previous commit is rebuilt and started again
   and the job turns red. Database changes are not undone — restore the backup if needed.

`.env`, media and the database are never touched by `git`.

---

## One-time setup

### 1. A deploy SSH key (on your PC, PowerShell)

```powershell
ssh-keygen -t ed25519 -f "$HOME\.ssh\worksphere_deploy" -N '""' -C "github-actions-deploy"
Get-Content "$HOME\.ssh\worksphere_deploy.pub"
```

On the server, add the printed public key line:

```bash
echo 'ssh-ed25519 AAAA...paste... github-actions-deploy' >> ~/.ssh/authorized_keys
```

Test from the PC: `ssh -i $HOME\.ssh\worksphere_deploy ubuntu@<server-ip> "docker ps"`.

### 2. Server prerequisites

- The app is cloned on the server and `.env` is in place (see `EC2_DEPLOY.md`).
- `ubuntu` is in the `docker` group.
- Private repo only: the server must be able to `git fetch` without a password. Create a
  read-only deploy key on the server (`ssh-keygen -t ed25519 -f ~/.ssh/github_repo -N ''`),
  add `~/.ssh/github_repo.pub` under GitHub → repo → Settings → Deploy keys, then
  `git remote set-url origin git@github.com:jayaprakash89159/HR-APP-Claude.git` and add to
  `~/.ssh/config`: `Host github.com` / `IdentityFile ~/.ssh/github_repo`.

### 3. GitHub settings (repo → Settings → Secrets and variables → Actions)

**Secrets**

| Name | Value |
|---|---|
| `EC2_HOST` | Server public IP (use an Elastic IP so it never changes) or domain |
| `EC2_SSH_KEY` | Whole content of `worksphere_deploy` (the private key, including the BEGIN/END lines) |
| `EC2_USER` | optional, default `ubuntu` |

**Variables** (all optional)

| Name | Default | Use |
|---|---|---|
| `EC2_APP_DIR` | `/home/ubuntu/worksphere` | Folder of the app on the server (`pwd` inside it) |
| `DEPLOY_BRANCH` | `readiness/day1-blockers` | Set to `main` once you work from `main` |
| `COMPOSE_FILES` | `-f docker-compose.ec2.yml` | With HTTPS: `-f docker-compose.ec2.yml -f docker-compose.tls.yml` |

### 4. SSH access for GitHub (pick one)

GitHub's runners connect from changing IP addresses, so the security group must let them in.

**A. Simple:** Security group → inbound SSH 22 from `0.0.0.0/0`. Only key logins are
possible on Ubuntu EC2, but the port is visible to the internet.

**B. Recommended:** keep 22 limited to your own IP; the workflow opens it for the runner's
IP during the deploy and closes it afterwards.

1. IAM → create user `github-deploy` with this inline policy (put your region, account id
   and security group id):
   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{
       "Effect": "Allow",
       "Action": ["ec2:AuthorizeSecurityGroupIngress", "ec2:RevokeSecurityGroupIngress"],
       "Resource": "arn:aws:ec2:ap-southeast-2:<account-id>:security-group/<sg-id>"
     }]
   }
   ```
2. Create an access key for it and add secrets `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`.
3. Add variables `AWS_SECURITY_GROUP_ID` (`sg-...`) and `AWS_REGION` (e.g. `ap-southeast-2`).

### 5. Approve deploys by hand (optional)

Settings → Environments → `production` → **Required reviewers** → add yourself.
Each deploy then waits for your click in the Actions tab.

---

## Everyday use

```bash
git add . && git commit -m "..." && git push      # tests run, then it deploys
```

- Watch it: GitHub → **Actions** tab.
- Re-deploy without a new commit: Actions → CI/CD → **Run workflow**.
- Run the CI tests on your PC:
  `python manage.py test --settings=worksphere.settings_ci`
- Deploy by hand on the server (same script):
  `APP_DIR=$PWD bash scripts/deploy_ec2.sh readiness/day1-blockers`
- Restore a backup:
  `docker exec -i worksphere_postgres pg_restore -U worksphere -d worksphere_hr --clean --if-exists --no-owner < ~/backups/<file>.dump`
