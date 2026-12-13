# 🚀 Step-by-Step Security Implementation Guide

## 📋 Overview

This guide will walk you through implementing the complete security fixes for your Discord bots, both for regular deployment and secure Docker deployment.

---

## 📁 Project Structure After Implementation

```
pebbies/
├── docs/                              # Documentation (excluded from Docker)
│   ├── IMPLEMENTATION_GUIDE.md        # This file
│   └── security/                      # Security documentation
│       ├── CRITICAL_SECURITY_ACTIONS.md
│       ├── DOCKER_SECURITY_GUIDE.md
│       ├── SECURITY_ASSESSMENT_REPORT.md
│       ├── SECURITY_AUDIT.md
│       ├── SECURITY_FIXES_APPLIED.md
│       └── SQL_SECURITY_FIXES.md
├── secrets/                           # Docker secrets (created during setup)
│   ├── bot1_discord_token.txt         # (will be created)
│   ├── bot1_database_url.txt          # (will be created)
│   └── ...                           # (other secrets)
├── Bot1/
│   ├── main.py                       # ✅ Updated with security fixes
│   ├── security_config.py            # ✅ New security framework
│   ├── rotate_credentials.py         # ✅ Credential rotation tool
│   ├── setup_security.sh             # ✅ Security setup script
│   ├── .env                          # ⚠️  Needs credential updates
│   └── .env.example                  # ✅ Template for secure setup
├── Bot2/ ... Bot4/                   # 🔧 Need to be updated
├── secure_credentials_loader.py      # ✅ Docker secrets integration
├── setup_docker_secrets.sh           # ✅ Docker secrets setup
├── deploy_secure.sh                  # ✅ Secure deployment automation
├── Dockerfile.secure                 # ✅ Secure container build
├── docker-compose.secure.yml         # ✅ Secure orchestration
├── .dockerignore.secure             # ✅ Secure ignore rules
└── .env.docker                      # ⚠️  Will be created
```

---

## 🎯 Implementation Path Options

### Option A: Secure Local Deployment (Faster)
- Fix credentials immediately 
- Keep running locally with enhanced security
- Can migrate to Docker later

### Option B: Full Docker Security (Recommended)
- Complete containerized security
- Production-ready deployment
- Zero credential exposure

**Choose your path below:**

---

# 🔧 Option A: Secure Local Deployment

## Step 1: Secure Bot1 Credentials (CRITICAL - Do This First)

### 1.1 Rotate Bot1 Credentials
```bash
cd /Users/brie592/Documents/pebbies/Bot1

# Run the credential rotation tool
python3 rotate_credentials.py
```

**What this does:**
- Generates new secure dashboard credentials
- Creates new Flask secret key
- Backs up current .env file
- Prompts you for new Discord token and database URL

### 1.2 Get New Discord Bot Token
1. Go to https://discord.com/developers/applications
2. Select your Bot1 application
3. Go to "Bot" section
4. Click "Reset Token" 
5. Copy the new token
6. When prompted by `rotate_credentials.py`, paste the new token

### 1.3 Get New Database Credentials
1. Log into your database provider (Render)
2. Create a new database user with a strong password
3. Generate new connection string
4. When prompted by `rotate_credentials.py`, paste the new database URL

### 1.4 Update Bot Owner ID
```bash
# Edit the .env file
nano Bot1/.env

# Replace REPLACE_WITH_YOUR_DISCORD_ID with your actual Discord user ID
# To get your Discord ID:
# 1. Enable Developer Mode in Discord (Settings > Advanced > Developer Mode)
# 2. Right-click your username anywhere
# 3. Click "Copy ID"
```

## Step 2: Test Bot1 Security

### 2.1 Verify Configuration
```bash
cd /Users/brie592/Documents/pebbies/Bot1

# Run security verification
./setup_security.sh
# Choose option 2 "Validate current configuration"
```

### 2.2 Start Bot1 Securely
```bash
cd /Users/brie592/Documents/pebbies/Bot1
python3 main.py
```

**What to look for:**
- ✅ "Successfully loaded credentials for bot1"
- ✅ "Security configuration validated successfully"
- ✅ Bot connects to Discord without errors
- ✅ Admin commands work with new permission system

### 2.3 Test Security Features
```bash
# Check security logs
tail -f Bot1/security.log

# Try admin command with non-admin account (should be denied)
# Try force sync command (should require permission)
# Verify audit logging is working
```

## Step 3: Secure Other Bots (Bot2, Bot3, Bot4, etc.)

### 3.1 Copy Security Framework to Other Bots

**For Bot2:**
```bash
# Copy security files
cp Bot1/security_config.py Bot2/
cp Bot1/rotate_credentials.py Bot2/
cp Bot1/setup_security.sh Bot2/
cp Bot1/.env.example Bot2/

# Update Bot2's main file
# Add these imports at the top of Bot2/star.py:
```

Add to `Bot2/star.py`:
```python
# Add after existing imports
from security_config import (
    security_config, rate_limiter, audit_logger, 
    require_permission, check_rate_limit
)

# Replace any hardcoded permission checks with:
@require_permission('admin_commands')
async def your_admin_command(interaction):
    # Your command code here
```

**Repeat for Bot3, Bot4, GizBot, Viluna, Solstice:**
```bash
for bot in Bot3 Bot4 gizbot viluna solstice; do
    cp Bot1/security_config.py $bot/ 2>/dev/null || true
    cp Bot1/rotate_credentials.py $bot/ 2>/dev/null || true
    cp Bot1/setup_security.sh $bot/ 2>/dev/null || true
    cp Bot1/.env.example $bot/ 2>/dev/null || true
done
```

### 3.2 Rotate Credentials for Each Bot
```bash
# For each bot directory
cd Bot2
python3 rotate_credentials.py

cd ../Bot3
python3 rotate_credentials.py

# Repeat for all bots
```

---

# 🐳 Option B: Full Docker Security (Production Ready)

## Step 1: Prepare for Docker Deployment

### 1.1 Complete Option A First
- Follow all steps in Option A to secure your bots locally
- Ensure all bots are working with the new security system
- Test that credentials are properly rotated

### 1.2 Set Up Docker Secrets
```bash
cd /Users/brie592/Documents/pebbies

# Run the Docker secrets setup
./setup_docker_secrets.sh
```

**This will prompt you for:**
- Discord tokens for all bots
- Database URLs
- Dashboard passwords
- Webhook URLs (optional)

**What it creates:**
- `secrets/` directory with secure permissions (700)
- Individual secret files with secure permissions (600)
- Adds secrets to `.gitignore`

### 1.3 Apply Secure Docker Configuration
```bash
# Use the deployment script
./deploy_secure.sh

# Choose option 1: "Setup secrets and deploy (first time)"
```

**What this does:**
- Copies secure Docker configurations
- Builds containers with security hardening
- Deploys all bots with Docker secrets
- Sets up monitoring and health checks

## Step 2: Verify Docker Security

### 2.1 Check Security Configuration
```bash
# Verify secrets are not exposed
docker-compose exec bot1 env | grep -E "(TOKEN|PASSWORD|SECRET)"
# Should show NO sensitive values

# Verify non-root execution
docker-compose exec bot1 whoami
# Should show "botuser" not "root"

# Check secrets are properly mounted
docker-compose exec bot1 ls -la /run/secrets/
# Should show secret files with proper permissions
```

### 2.2 Monitor Deployment
```bash
# Check all services are running
docker-compose ps

# Monitor logs (sensitive data is automatically filtered)
docker-compose logs -f

# Check individual bot
docker-compose logs bot1
```

### 2.3 Test Security Features
```bash
# Test admin commands still work
# Try commands from different permission levels
# Verify audit logging in containers

# Check security logs
docker-compose exec bot1 cat /app/logs/security.log
```

---

## 🔍 Verification Checklist

After completing either option, verify:

### ✅ Credential Security
- [ ] All `.env` files have new, strong credentials
- [ ] No credentials visible in `docker inspect` (Docker option)
- [ ] Old Discord tokens have been deactivated
- [ ] Database old users have been removed
- [ ] `secrets/` directory is in `.gitignore`

### ✅ Access Control
- [ ] Admin commands require proper permissions
- [ ] Hardcoded user IDs are replaced with role-based permissions
- [ ] Bot trap uses permission system, not hardcoded IDs
- [ ] Audit logging captures administrative actions

### ✅ System Security
- [ ] Bots run as non-root user (Docker option)
- [ ] Resource limits are applied (Docker option)
- [ ] Health checks are working (Docker option)
- [ ] No documentation files in containers (Docker option)

### ✅ Operational Security
- [ ] Security logs are being generated
- [ ] Credential rotation tools are working
- [ ] Backup procedures are in place
- [ ] Monitoring is functional

---

## 🚨 Critical Security Notes

### ⚠️ Before Going Live
1. **Test thoroughly** - Run all bot functions
2. **Monitor logs** - Check for security events
3. **Verify permissions** - Test with different user roles
4. **Backup secrets** - Have recovery procedures ready

### ⚠️ Ongoing Security
1. **Monthly credential rotation** - Use the rotation tools
2. **Regular security reviews** - Check logs for anomalies
3. **Keep containers updated** - Rebuild images regularly
4. **Monitor resource usage** - Watch for unusual patterns

### ⚠️ Emergency Procedures
If credentials are compromised:

**Immediate Actions:**
```bash
# Stop affected bots
docker-compose stop bot1  # or python process

# Rotate credentials immediately
cd Bot1
python3 rotate_credentials.py

# Or for Docker:
echo -n "new_token" > secrets/bot1_discord_token.txt
docker-compose restart bot1
```

**Investigation:**
```bash
# Check security logs
grep "SECURITY_EVENT" Bot1/security.log
# or
docker-compose exec bot1 grep "SECURITY_EVENT" /app/logs/security.log

# Review recent administrative actions
grep "ADMIN_ACTION" Bot1/security.log
```

---

## 🎯 Quick Decision Matrix

| Priority | Situation | Recommended Path |
|----------|-----------|------------------|
| **URGENT** | Production bots with exposed credentials | Option A immediately, then Option B |
| **HIGH** | Development environment | Option B for learning Docker security |
| **MEDIUM** | Single bot deployment | Option A is sufficient |
| **LOW** | Testing/learning | Either option works |

---

## 📞 Support and Troubleshooting

### Common Issues

**Problem: `security_config` module not found**
```bash
# Ensure security_config.py is in the same directory as main.py
cp Bot1/security_config.py [BotDirectory]/
```

**Problem: Permission denied errors**
```bash
# Check file permissions
chmod +x setup_security.sh
chmod 600 .env
```

**Problem: Docker secrets not working**
```bash
# Verify secrets directory exists and has correct permissions
ls -la secrets/
# Should show 700 (drwx------)

# Check individual secret files
ls -la secrets/bot1_discord_token.txt
# Should show 600 (-rw-------)
```

**Problem: Bot won't start after updates**
```bash
# Check configuration
cd Bot1
./setup_security.sh
# Choose option 2 "Validate current configuration"

# Check logs for specific errors
tail -n 50 security.log
```

---

## ✅ Success Criteria

You'll know the implementation is successful when:

1. **All bots start without credential errors**
2. **Security logs show proper audit trails**
3. **Admin commands work with new permission system**
4. **No sensitive data visible in Docker containers** (if using Docker)
5. **Credential rotation tools work correctly**
6. **Health checks pass** (if using Docker)

---

## 🎉 Congratulations!

Once you complete this implementation:
- ✅ Your bots are **completely secure** from credential exposure
- ✅ You have **production-ready** deployment processes
- ✅ **Audit logging** provides security monitoring
- ✅ **Role-based permissions** replace hardcoded access controls
- ✅ **Automated tools** make ongoing security management easy

Your Discord bots are now enterprise-grade secure! 🛡️

---

*Need help? Check the detailed guides in `docs/security/` or review the troubleshooting section above.*