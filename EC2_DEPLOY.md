# WorkSphere HR — AWS EC2 deployment

Server: **3.107.68.96** (Elastic IP), Ubuntu 24.04, user `ubuntu`.
Firewall (security group): 22 from your IP only · 80 and 443 from anywhere. Nothing else.

The code comes from GitHub (branch `readiness/day1-blockers`). Files that are
deliberately not in git are uploaded separately from `D:\HR APP CLaude\ec2_files\`:
`env.ec2` (production `.env`), `worksphere_db.dump` (database) and `media.tgz`
(uploaded files). These hold passwords and employee data: never commit them
(the repo is public). The built mobile app (`mobile/build/web`) is in git.

## 1. Connect (Windows PowerShell, in the folder with the key)

```powershell
cd "C:\Users\jayap\Downloads\HR PEM"
icacls .\hrpem.pem /inheritance:r
icacls .\hrpem.pem /grant:r "$($env:USERNAME):(R)"
ssh -i .\hrpem.pem ubuntu@3.107.68.96
```

## 2. Install Docker (once, on the server)

```bash
sudo apt-get update -y && sudo apt-get upgrade -y
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
exit        # then ssh in again
docker compose version
```

Small instance (2 GB RAM)? Add swap:

```bash
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
```

## 3. Upload the private files (from your PC)

```powershell
scp -i .\hrpem.pem -r "D:\HR APP CLaude\ec2_files" ubuntu@3.107.68.96:~/
```

## 4. Clone and put the files in place (on the server)

```bash
cd ~
git clone -b readiness/day1-blockers https://github.com/jayaprakash89159/HR-APP-Claude.git worksphere
cd ~/worksphere
cp ~/ec2_files/env.ec2 .env
ls .env mobile/build/web/index.html          # both must exist (the mobile build comes from git)
```

Private repo: username = your GitHub username, password = a Personal Access Token.

## 5. First start, with your existing data

```bash
cd ~/worksphere
docker compose -f docker-compose.ec2.yml up -d postgres redis
sleep 20
docker exec -i worksphere_postgres pg_restore -U worksphere -d worksphere_hr --clean --if-exists --no-owner < ~/ec2_files/worksphere_db.dump
docker compose -f docker-compose.ec2.yml up -d --build          # first build: 5-10 minutes
docker run --rm -v worksphere_media_files:/m -v ~/ec2_files:/b alpine sh -c "tar xzf /b/media.tgz -C /m"
docker compose -f docker-compose.ec2.yml ps
```

`pg_restore` may print a few "does not exist, skipping" notices on a fresh database — that is normal.

Open: **http://3.107.68.96/** (web) and **http://3.107.68.96/m/** (mobile app).
Logins and passwords are the same as on the office PC.

## 6. HTTPS (needed for camera/GPS clock-in in the mobile app)

1. DNS: add an A record `hr.vishwainfra.in → 3.107.68.96`.
2. On the server:
   ```bash
   sudo apt-get install -y certbot
   docker compose -f docker-compose.ec2.yml stop nginx
   sudo certbot certonly --standalone --cert-name worksphere -d hr.vishwainfra.in
   ```
3. In `.env`: `USE_TLS=True`, add `hr.vishwainfra.in` to `ALLOWED_HOSTS`, set
   `CSRF_TRUSTED_ORIGINS=https://hr.vishwainfra.in`.
4. Start with HTTPS:
   ```bash
   docker compose -f docker-compose.ec2.yml -f docker-compose.tls.yml up -d
   ```

## Everyday

```bash
cd ~/worksphere
docker compose -f docker-compose.ec2.yml ps                    # status
docker compose -f docker-compose.ec2.yml logs -f django        # live logs
docker compose -f docker-compose.ec2.yml restart               # restart all
docker exec worksphere_postgres pg_dump -U worksphere -d worksphere_hr -Fc > ~/backup_$(date +%F).dump
```

Updating the code later:
`cd ~/worksphere && git pull && docker compose -f docker-compose.ec2.yml up -d --build`
(`.env` is git-ignored, so `git pull` never touches it).
If the mobile app changed, rebuild it on the PC
(`flutter build web --base-href /m/ --dart-define=API_BASE_URL=`), then
`git add -f mobile/build/web`, commit and push; `git pull` on the server picks it up.
