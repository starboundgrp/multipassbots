"""
Bot Security Update Script
Automatically applies security framework to all bots
"""

import os
import shutil
import subprocess
from pathlib import Path

def update_bot_security(bot_directory):
    """Update a single bot with security framework"""
    bot_path = Path(bot_directory)
    bot_name = bot_path.name
    
    print(f" Updating {bot_name}...")
    
    security_files = [
        "security_config.py",
        "rotate_credentials.py", 
        "setup_security.sh"
    ]
    
    source_dir = Path("Bot1")
    
    for file in security_files:
        source_file = source_dir / file
        dest_file = bot_path / file
        
        if source_file.exists():
            shutil.copy2(source_file, dest_file)
            print(f"   Copied {file}")
            
            if file.endswith('.sh'):
                os.chmod(dest_file, 0o755)
        else:
            print(f"  ️  {file} not found in Bot1")
    
    env_example = bot_path / ".env.example"
    if not env_example.exists():
        with open(env_example, 'w') as f:
            f.write(f"""# {bot_name} Environment Variables Template

DISCORD_TOKEN="your_discord_bot_token_here"

BOT_OWNER_ID="your_discord_user_id_here"

""")
        print(f"   Created .env.example")
    
    main_files = []
    for pattern in ["main.py", "bot.py", "*.py"]:
        main_files.extend(list(bot_path.glob(pattern)))
    
    if main_files:
        main_file = max([f for f in main_files if f.name not in security_files], 
                       key=lambda x: x.stat().st_size, default=None)
        
        if main_file:
            backup_file = bot_path / f"{main_file.stem}.backup.py"
            shutil.copy2(main_file, backup_file)
            print(f"   Backed up {main_file.name} to {backup_file.name}")
            
            return main_file
    
    return None

def show_manual_steps(bot_name, main_file):
    """Show manual steps needed for each bot"""
    print(f"""
 Manual Steps for {bot_name}:
=================================

1. Add security imports to {main_file.name}:
   
   Add after existing imports:
   ```python
   from security_config import (
       security_config, audit_logger, require_permission
   )
   import logging
   
   logging.basicConfig(level=logging.INFO)
   ```

2. Replace hardcoded permission checks:
   
   Find lines like:
   ```python
   if str(interaction.user.id) != BOT_OWNER_ID:
   ```
   
   Replace with:
   ```python
   user_roles = {{role.id for role in getattr(interaction.user, 'roles', [])}}
   if not security_config.has_permission(interaction.user.id, user_roles, 'admin_commands'):
       audit_logger.log_permission_denied(interaction.user.id, str(interaction.user), "command_name")
   ```

3. Rotate credentials:
   ```bash
   cd {bot_name}
   python3 rotate_credentials.py
   ```

4. Test the bot:
   ```bash
   cd {bot_name}
   python3 {main_file.name}
   ```
""")

def main():
    """Main update process"""
    print(" Bot Security Update Script")
    print("=" * 40)
    
    bot_directories = []
    for item in os.listdir('.'):
        if os.path.isdir(item) and item.startswith('Bot') and item != 'Bot1':
            bot_directories.append(item)
    
    other_bots = ['gizbot', 'viluna', 'solstice']
    for bot in other_bots:
        if os.path.isdir(bot):
            bot_directories.append(bot)
    
    if not bot_directories:
        print("No bot directories found to update.")
        return
    
    print(f"Found bots to update: {', '.join(bot_directories)}")
    print()
    
    updated_bots = []
    
    for bot_dir in bot_directories:
        try:
            main_file = update_bot_security(bot_dir)
            if main_file:
                updated_bots.append((bot_dir, main_file))
                print(f"   {bot_dir} security framework copied")
            else:
                print(f"  ️  Could not find main file for {bot_dir}")
        except Exception as e:
            print(f"   Error updating {bot_dir}: {e}")
        
        print()
    
    print(" MANUAL STEPS REQUIRED")
    print("=" * 40)
    
    for bot_name, main_file in updated_bots:
        show_manual_steps(bot_name, main_file)
    
    print("""
 SUMMARY:
==========
1.  Security framework files copied to all bots
2.  Backup files created
3. ️  Manual code updates required (see above)
4. ️  Credential rotation required for each bot

 For detailed help, see: docs/IMPLEMENTATION_GUIDE.md
""")

if __name__ == "__main__":
    main()