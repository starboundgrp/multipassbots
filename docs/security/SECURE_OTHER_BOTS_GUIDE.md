# 🔧 How to Secure Your Other Bots (Step 3 Simplified)

## 📋 What You Need to Do

You have **6 other bots** that need the same security fixes as Bot1:
- Bot2, Bot3, Bot4, GizBot, Viluna, Solstice

Each bot needs:
1. **Security framework files** (copied from Bot1)
2. **Code updates** (replace hardcoded permission checks)
3. **Credential rotation** (new secure credentials)

---

## 🚀 EASY METHOD: Use the Automation Script

### Step 1: Run the Automation Script
```bash
cd /Users/brie592/Documents/pebbies
python3 update_bot_security.py
```

**This will automatically:**
- ✅ Copy security framework files to all bots
- ✅ Create backup copies of existing bot files
- ✅ Create .env.example templates
- ✅ Show you exactly what manual changes are needed

### Step 2: Follow the Manual Instructions
The script will show you exactly what to change in each bot. The changes follow this pattern:

**FIND this type of code:**
```python
if str(interaction.user.id) != BOT_OWNER_ID:
    await interaction.response.send_message("Permission denied", ephemeral=True)
    return
```

**REPLACE with this:**
```python
user_roles = {role.id for role in getattr(interaction.user, 'roles', [])}
if not security_config.has_permission(interaction.user.id, user_roles, 'admin_commands'):
    audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "command_name")
    await interaction.response.send_message("Permission denied", ephemeral=True)
    return
```

---

## 🔧 MANUAL METHOD: Do It Yourself

If you prefer to do it manually, here's exactly what to do for each bot:

### For Each Bot Directory (Bot2, Bot3, Bot4, etc.):

#### Step 1: Copy Security Files
```bash
# Example for Bot2 (repeat for Bot3, Bot4, etc.)
cp Bot1/security_config.py Bot2/
cp Bot1/rotate_credentials.py Bot2/
cp Bot1/setup_security.sh Bot2/
chmod +x Bot2/setup_security.sh
```

#### Step 2: Add Security Framework to Bot Code

**At the top of the main bot file** (after existing imports):
```python
# Import security framework
from security_config import (
    security_config, audit_logger, require_permission
)
import logging

# Configure logging
logging.basicConfig(level=logging.INFO)
```

#### Step 3: Replace Permission Checks

**Find all instances of:**
- `if str(interaction.user.id) != BOT_OWNER_ID:`
- `if interaction.user.id == 849354637861191742:`
- `if ctx.author.id != BOT_OWNER_ID:`

**Replace each one with:**
```python
user_roles = {role.id for role in getattr(interaction.user, 'roles', [])}
if not security_config.has_permission(interaction.user.id, user_roles, 'admin_commands'):
    audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "command_name")
```

#### Step 4: Rotate Bot Credentials
```bash
cd Bot2  # (or Bot3, Bot4, etc.)
python3 rotate_credentials.py
```

#### Step 5: Test the Bot
```bash
python3 main.py  # (or whatever the main file is called)
```

---

## 📊 Specific Examples by Bot

### Bot2 (star.py) - PARTIALLY DONE ✅
Bot2 has already been started. You need to finish these commands:
- `spin` (line ~2197)
- `addstars` (line ~2471) 
- `removestars` (line ~2490)

Find these lines and replace the permission checks as shown above.

### Bot3 (bot.py)
Look for any hardcoded permission checks and replace them.

### Bot4 (main.py)
This bot probably has similar patterns to Bot1. Look for admin commands.

### GizBot (gizbot.py)
Check for any owner-only commands.

### Viluna & Solstice
Check their main files for hardcoded permission checks.

---

## 🔍 How to Find What Needs Changing

For each bot, search for these patterns in their code:

```bash
# Search for hardcoded owner checks
grep -n "BOT_OWNER_ID" Bot2/*.py
grep -n "849354637861191742" Bot2/*.py
grep -n "interaction.user.id.*!=" Bot2/*.py
```

**Any line that shows up needs to be updated with the new security framework.**

---

## ✅ Verification Steps

After updating each bot:

### 1. Test Security Framework Import
```bash
cd Bot2
python3 -c "from security_config import security_config; print('✅ Security framework loaded')"
```

### 2. Test Bot Startup
```bash
python3 main.py  # Should start without errors
```

### 3. Test Admin Commands
- Try admin commands with bot owner account (should work)
- Try admin commands with regular user account (should be denied)
- Check that security.log file is created

---

## 📋 Quick Checklist

For each bot, verify:
- [ ] ✅ Security files copied (security_config.py, rotate_credentials.py, setup_security.sh)
- [ ] ✅ Main bot file has security imports added
- [ ] ✅ All hardcoded permission checks replaced  
- [ ] ✅ Credentials rotated using rotate_credentials.py
- [ ] ✅ Bot starts without errors
- [ ] ✅ Admin commands work with new permission system
- [ ] ✅ Security logging enabled

---

## 🆘 Troubleshooting

### "ModuleNotFoundError: No module named 'security_config'"
```bash
# Make sure security_config.py is in the same directory as your bot file
ls -la Bot2/security_config.py
```

### "Permission denied" errors
```bash
# Make sure setup_security.sh is executable
chmod +x Bot2/setup_security.sh
```

### Bot won't start after changes
```bash
# Check for syntax errors
python3 -m py_compile Bot2/star.py

# Check configuration
cd Bot2
./setup_security.sh  # Choose option 2 to validate
```

---

## 🎯 Expected Time

- **Using automation script**: 30 minutes total
- **Manual method**: 10-15 minutes per bot

---

## ✅ Success Criteria

You're done when:
1. All bots start without "ModuleNotFoundError" 
2. Admin commands work with the new permission system
3. Security logs are being created in each bot directory
4. No hardcoded user IDs remain in permission checks

---

**Once you finish this step, all your bots will have the same security level as Bot1!** 🛡️

*Need help? The automation script (`python3 update_bot_security.py`) will show you exactly what needs to be done for each bot.*