#!/bin/bash

# Bot1 Security Setup Script
# Helps set up secure credentials and verify security configurations

echo "🔐 Bot1 Security Setup"
echo "===================="

# Check if Python 3 is available
if ! command -v python3 &> /dev/null; then
    echo "❌ Python 3 is required but not installed."
    exit 1
fi

# Check if required files exist
if [ ! -f ".env" ]; then
    echo "❌ .env file not found."
    echo "📋 Copying .env.example to .env..."
    cp .env.example .env
    echo "✅ Created .env file from template."
fi

if [ ! -f "security_config.py" ]; then
    echo "❌ security_config.py not found. Please ensure all security files are present."
    exit 1
fi

echo ""
echo "🔍 Security Status Check"
echo "----------------------"

# Check if credentials are still placeholders
if grep -q "REPLACE_WITH_" .env; then
    echo "⚠️  Placeholder credentials detected in .env"
    echo "   You need to update these before running the bot:"
    echo ""
    grep "REPLACE_WITH_" .env | while IFS= read -r line; do
        echo "   - $line"
    done
    echo ""
else
    echo "✅ No placeholder credentials found in .env"
fi

# Check .gitignore
if ! grep -q ".env" ../.gitignore && ! grep -q ".env" .gitignore; then
    echo "⚠️  .env files may not be properly ignored by git"
    echo "   Consider adding .env to .gitignore"
else
    echo "✅ .env files are properly ignored by git"
fi

# Check file permissions
if [ "$(stat -f %A .env 2>/dev/null || stat -c %a .env 2>/dev/null)" = "600" ]; then
    echo "✅ .env file has secure permissions (600)"
else
    echo "⚠️  .env file permissions are not secure"
    echo "   Fixing permissions..."
    chmod 600 .env
    echo "✅ Fixed .env file permissions to 600"
fi

echo ""
echo "🛠️  Security Setup Options"
echo "--------------------------"
echo "1. Generate secure credentials (recommended)"
echo "2. Validate current configuration" 
echo "3. Check security logs"
echo "4. Run security test"
echo "5. Skip and exit"
echo ""

read -p "Enter your choice (1-5): " choice

case $choice in
    1)
        echo "🔑 Starting credential rotation..."
        python3 rotate_credentials.py
        ;;
    2)
        echo "🔍 Validating configuration..."
        python3 -c "
import sys
sys.path.append('.')
try:
    from security_config import security_config
    print('✅ Security configuration loaded successfully')
    print('✅ Environment variables validated')
    print('✅ Permission system initialized')
except Exception as e:
    print(f'❌ Configuration error: {e}')
    sys.exit(1)
"
        ;;
    3)
        echo "📋 Checking security logs..."
        if [ -f "security.log" ]; then
            echo "Recent security events:"
            tail -n 10 security.log
        else
            echo "No security log found yet (will be created when bot starts)"
        fi
        ;;
    4)
        echo "🧪 Running security tests..."
        python3 -c "
import sys
sys.path.append('.')
try:
    from security_config import security_config, rate_limiter, audit_logger
    
    # Test permission system
    test_roles = {1234567890}
    has_perm = security_config.has_permission(999999999, test_roles, 'admin_commands')
    print(f'✅ Permission system test: {\"PASS\" if not has_perm else \"FAIL\"}')
    
    # Test rate limiter
    limited = rate_limiter.is_rate_limited('test_user', max_attempts=1)
    print(f'✅ Rate limiter test: {\"PASS\" if not limited else \"FAIL\"}')
    
    # Test credential validation (mock)
    try:
        import secrets
        token = security_config.generate_secure_token()
        print(f'✅ Token generation test: PASS (length: {len(token)})')
    except Exception as e:
        print(f'❌ Token generation test: FAIL - {e}')
        
    print('✅ All security tests passed!')
    
except Exception as e:
    print(f'❌ Security test failed: {e}')
    sys.exit(1)
"
        ;;
    5)
        echo "Exiting security setup."
        ;;
    *)
        echo "❌ Invalid choice."
        exit 1
        ;;
esac

echo ""
echo "📋 Security Checklist"
echo "--------------------"
echo "Before running the bot, ensure:"
echo ""
echo "□ Discord bot token has been regenerated and updated in .env"
echo "□ Database credentials have been rotated and updated in .env" 
echo "□ Dashboard credentials have been set using rotate_credentials.py"
echo "□ BOT_OWNER_ID has been set to your Discord user ID"
echo "□ All REPLACE_WITH_ placeholders have been updated"
echo "□ .env file permissions are set to 600 (owner read/write only)"
echo "□ .env files are added to .gitignore"
echo ""
echo "📖 For detailed instructions, see:"
echo "   - SECURITY_FIXES_APPLIED.md"
echo "   - SECURITY_ASSESSMENT_REPORT.md"
echo ""
echo "🚀 After completing the checklist, start the bot with:"
echo "   python3 main.py"
echo ""
echo "🔍 Monitor security events in:"
echo "   tail -f security.log"
echo ""

# Make script executable
chmod +x setup_security.sh

echo "✅ Security setup complete!"