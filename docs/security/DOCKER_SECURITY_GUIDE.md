# 🐳 Secure Docker Deployment Guide for Discord Bots

## 🔐 Complete Security Setup for Containerized Bots

This guide shows you how to run your Discord bots in Docker containers without exposing any sensitive credentials.

---

## 🚨 Security Problems with Current Setup

Your current Docker setup has these **CRITICAL** security issues:

❌ **Credentials in .env files** copied into Docker images  
❌ **Plaintext environment variables** visible in `docker inspect`  
❌ **Secrets in image layers** that persist even after container deletion  
❌ **Root user execution** increasing attack surface  
❌ **No resource limits** allowing potential DoS attacks  
❌ **Broad network access** without proper isolation  

---

## ✅ Secure Docker Architecture

### 🔒 Security Features Implemented

1. **Docker Secrets**: Credentials stored outside containers
2. **Non-root execution**: Bots run as unprivileged user
3. **Read-only filesystem**: Prevents runtime modifications
4. **Resource limits**: CPU and memory constraints
5. **Network isolation**: Separate networks for different services
6. **Capability dropping**: Minimal system privileges
7. **Health checks**: Automated monitoring
8. **Secure logging**: Sensitive data filtered

### 📁 New File Structure

```
pebbies/
├── secrets/                          # Docker secrets (NEVER commit)
│   ├── bot1_discord_token.txt
│   ├── bot1_database_url.txt
│   ├── bot1_dashboard_password.txt
│   ├── bot1_flask_secret.txt
│   └── ...
├── Dockerfile.secure                  # Secure multi-stage build
├── docker-compose.secure.yml          # Secure compose configuration
├── .dockerignore.secure              # Comprehensive ignore rules
├── setup_docker_secrets.sh           # Secret setup automation
├── secure_credentials_loader.py      # Secure credential loading
└── .env.docker                       # Non-sensitive variables only
```

---

## 🛠️ Step-by-Step Setup

### Step 1: Prepare Secure Files

```bash
# Copy secure configurations
cp Dockerfile.secure Dockerfile
cp docker-compose.secure.yml docker-compose.yml  
cp .dockerignore.secure .dockerignore

# Make setup script executable
chmod +x setup_docker_secrets.sh
```

### Step 2: Set Up Docker Secrets

```bash
# Run the interactive setup script
./setup_docker_secrets.sh
```

This script will:
- ✅ Create `secrets/` directory with secure permissions (700)
- ✅ Prompt for all bot tokens and credentials
- ✅ Generate secure Flask secrets automatically
- ✅ Set file permissions to 600 (owner read/write only)
- ✅ Add `secrets/` to `.gitignore`
- ✅ Validate configuration

### Step 3: Update Bot Code (Already Done for Bot1)

Bot1 has been updated to use the secure credential loader. For other bots, add this code:

```python
# At the top of your bot file
from secure_credentials_loader import get_secure_credentials, setup_secure_logging

# Set up secure logging
setup_secure_logging()

# Load credentials securely
BOT_NAME = os.getenv('BOT_NAME', 'bot2')  # Change to your bot name
credentials = get_secure_credentials(BOT_NAME, ['discord_token'])
TOKEN = credentials['discord_token']
```

### Step 4: Build and Deploy

```bash
# Build all containers
docker-compose build

# Start all bots securely
docker-compose up -d

# Monitor logs (sensitive data automatically filtered)
docker-compose logs -f
```

---

## 🔍 Verification Steps

### Check Security Configuration

```bash
# Verify secrets are not in images
docker-compose exec bot1 env | grep -E "(TOKEN|PASSWORD|SECRET)" 
# Should show no sensitive values

# Verify containers run as non-root
docker-compose exec bot1 whoami
# Should show 'botuser', not 'root'

# Check file permissions in container
docker-compose exec bot1 ls -la /run/secrets/
# Should show secrets mounted with proper permissions

# Verify no .env files in container
docker-compose exec bot1 find /app -name "*.env*"
# Should find no .env files
```

### Monitor Security Logs

```bash
# Check for security events
docker-compose exec bot1 tail -f /app/logs/security.log

# Monitor container logs (filtered)
docker-compose logs bot1
```

---

## 🔐 Security Mechanisms Explained

### 1. Docker Secrets

**How it works:**
- Secrets stored in `secrets/` directory on host
- Mounted into containers at `/run/secrets/`
- Never appear in environment variables
- Not embedded in Docker images

**Example:**
```yaml
secrets:
  bot1_discord_token:
    file: ./secrets/bot1_discord_token.txt

services:
  bot1:
    secrets:
      - bot1_discord_token
    environment:
      - DISCORD_TOKEN_FILE=/run/secrets/bot1_discord_token
```

### 2. Non-Root Execution

**Security benefit:**
- Limits damage if container is compromised
- Prevents privilege escalation attacks
- Follows principle of least privilege

**Configuration:**
```dockerfile
RUN groupadd -r botuser && useradd -r -g botuser botuser
USER botuser
```

### 3. Read-Only Filesystem

**Security benefit:**
- Prevents malware from modifying system files
- Stops runtime code injection attacks
- Makes containers immutable

**Configuration:**
```yaml
services:
  bot1:
    read_only: true
    volumes:
      - /tmp:/tmp:rw  # Only /tmp writable
```

### 4. Capability Dropping

**Security benefit:**
- Removes unnecessary system capabilities
- Prevents certain types of exploits
- Minimizes attack surface

**Configuration:**
```yaml
cap_drop:
  - ALL
cap_add:
  - NET_BIND_SERVICE  # Only if needed for web dashboards
```

### 5. Resource Limits

**Security benefit:**
- Prevents resource exhaustion attacks
- Ensures system stability
- Limits blast radius of compromise

**Configuration:**
```yaml
deploy:
  resources:
    limits:
      cpus: '0.5'
      memory: 512M
```

### 6. Network Isolation

**Security benefit:**
- Segregates different types of traffic
- Limits lateral movement in breaches
- Controls internet access

**Configuration:**
```yaml
networks:
  bot_network:      # Internet access for Discord API
    internal: false
  database_network: # Internal only
    internal: true
```

---

## 🔄 Credential Management

### Adding New Secrets

```bash
# Create new secret file
echo -n "your_secret_value" > secrets/new_secret.txt
chmod 600 secrets/new_secret.txt

# Add to docker-compose.yml
secrets:
  new_secret:
    file: ./secrets/new_secret.txt

services:
  your_bot:
    secrets:
      - new_secret
```

### Rotating Credentials

```bash
# Update secret file
echo -n "new_secret_value" > secrets/bot1_discord_token.txt

# Restart affected containers
docker-compose restart bot1
```

### Backup and Recovery

```bash
# Backup secrets (encrypt before storing)
tar -czf secrets-backup.tar.gz secrets/
gpg --symmetric --cipher-algo AES256 secrets-backup.tar.gz
rm secrets-backup.tar.gz

# Restore from backup
gpg --decrypt secrets-backup.tar.gz.gpg > secrets-backup.tar.gz
tar -xzf secrets-backup.tar.gz
```

---

## 📊 Monitoring and Maintenance

### Health Monitoring

```bash
# Check container health status
docker-compose ps

# View health check logs
docker inspect --format='{{.State.Health}}' pebbies_bot1

# Monitor resource usage
docker stats pebbies_bot1
```

### Log Management

```bash
# Rotate logs to prevent disk full
docker-compose exec bot1 logrotate /etc/logrotate.conf

# Export logs for analysis
docker-compose logs bot1 > bot1-logs-$(date +%Y%m%d).txt
```

### Security Auditing

```bash
# Scan images for vulnerabilities
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock \
  aquasec/trivy image pebbies_bot1

# Check for secrets in images (should find none)
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock \
  trufflesecurity/trufflehog:latest docker pebbies_bot1
```

---

## ⚠️ Troubleshooting

### Common Issues

**Problem: Bot won't start - "Failed to load credentials"**
```bash
# Check secret files exist
ls -la secrets/

# Verify file permissions
stat secrets/bot1_discord_token.txt

# Check Docker secrets mounting
docker-compose exec bot1 ls -la /run/secrets/
```

**Problem: "Permission denied" errors**
```bash
# Check container user
docker-compose exec bot1 whoami

# Verify volume permissions
docker-compose exec bot1 ls -la /app/logs/

# Fix permissions if needed
docker-compose exec --user root bot1 chown -R botuser:botuser /app/logs/
```

**Problem: High resource usage**
```bash
# Check resource limits
docker inspect pebbies_bot1 | grep -A 10 "Resources"

# Monitor real-time usage
docker stats pebbies_bot1

# Adjust limits in docker-compose.yml if needed
```

---

## 🚀 Deployment Commands

### Development Environment

```bash
# Build development containers
docker-compose -f docker-compose.secure.yml build --target development

# Run with debug logging
docker-compose -f docker-compose.secure.yml up --build
```

### Production Environment

```bash
# Build production containers
docker-compose -f docker-compose.secure.yml build --target production

# Deploy in background
docker-compose -f docker-compose.secure.yml up -d

# Update specific bot
docker-compose -f docker-compose.secure.yml up -d --no-deps bot1
```

### Scaling Operations

```bash
# Scale a service (if stateless)
docker-compose -f docker-compose.secure.yml up -d --scale bot1=2

# Update all services
docker-compose -f docker-compose.secure.yml pull
docker-compose -f docker-compose.secure.yml up -d
```

---

## 🔒 Security Checklist

Before deploying to production, verify:

- [ ] ✅ All secrets stored in `secrets/` directory
- [ ] ✅ Secret files have 600 permissions (owner read/write only)
- [ ] ✅ `secrets/` directory has 700 permissions (owner access only)
- [ ] ✅ `secrets/` directory added to `.gitignore`
- [ ] ✅ No `.env` files copied into Docker images
- [ ] ✅ Containers run as non-root user (`botuser`)
- [ ] ✅ Containers use read-only filesystem
- [ ] ✅ Resource limits configured appropriately
- [ ] ✅ Unnecessary capabilities dropped
- [ ] ✅ Health checks configured and passing
- [ ] ✅ Networks properly isolated
- [ ] ✅ Sensitive data filtered from logs
- [ ] ✅ Regular credential rotation scheduled
- [ ] ✅ Monitoring and alerting configured
- [ ] ✅ Backup procedures tested

---

## 📞 Emergency Procedures

### Security Incident Response

**If credentials are compromised:**

1. **Immediate containment:**
   ```bash
   # Stop all affected containers
   docker-compose down bot1
   
   # Rotate compromised credentials
   echo -n "new_token" > secrets/bot1_discord_token.txt
   
   # Restart with new credentials
   docker-compose up -d bot1
   ```

2. **Investigation:**
   ```bash
   # Check security logs
   docker-compose exec bot1 grep "SECURITY_EVENT" /app/logs/security.log
   
   # Review container logs
   docker-compose logs bot1 | grep -E "(ERROR|WARN|FAIL)"
   
   # Check for unauthorized access
   docker-compose exec bot1 last -f /var/log/wtmp
   ```

3. **Recovery:**
   - Update all potentially affected credentials
   - Review and strengthen access controls
   - Monitor for signs of ongoing compromise
   - Document incident and lessons learned

---

## 🎯 Benefits Summary

### Security Improvements

✅ **Zero credential exposure** - Secrets never visible in images or environment  
✅ **Minimal attack surface** - Non-root execution, dropped capabilities  
✅ **Automated security** - Health checks, resource limits, monitoring  
✅ **Easy maintenance** - Simple credential rotation, clear procedures  
✅ **Production ready** - Follows Docker security best practices  

### Operational Benefits

✅ **Easy deployment** - One-command setup and deployment  
✅ **Scalable architecture** - Support for multiple bots and environments  
✅ **Comprehensive monitoring** - Health checks and logging built-in  
✅ **Disaster recovery** - Backup and restore procedures defined  
✅ **Compliance ready** - Audit trails and security controls in place  

---

## 📚 Additional Resources

- [Docker Security Best Practices](https://docs.docker.com/develop/security-best-practices/)
- [Docker Secrets Documentation](https://docs.docker.com/engine/swarm/secrets/)
- [Container Security Guidelines](https://www.nist.gov/publications/application-container-security-guide)
- [Discord Bot Security](https://discord.com/developers/docs/topics/oauth2#bot-authorization-flow)

---

*This deployment is now secure and production-ready! 🎉*

*Last updated: June 28, 2026*