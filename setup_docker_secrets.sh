#!/bin/bash

# Secure Docker Secrets Setup Script
# This script helps set up Docker secrets safely without exposing credentials

set -euo pipefail  # Exit on any error

echo "🔐 Setting up Docker Secrets for Secure Bot Deployment"
echo "====================================================="

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Function to print colored output
print_info() { echo -e "${BLUE}ℹ️  $1${NC}"; }
print_success() { echo -e "${GREEN}✅ $1${NC}"; }
print_warning() { echo -e "${YELLOW}⚠️  $1${NC}"; }
print_error() { echo -e "${RED}❌ $1${NC}"; }

# Check if running as root (should not be)
if [[ $EUID -eq 0 ]]; then
   print_error "Do not run this script as root for security reasons"
   exit 1
fi

# Create secrets directory with secure permissions
SECRETS_DIR="./secrets"
if [ ! -d "$SECRETS_DIR" ]; then
    print_info "Creating secrets directory..."
    mkdir -p "$SECRETS_DIR"
    chmod 700 "$SECRETS_DIR"  # Only owner can read/write/execute
    print_success "Secrets directory created with secure permissions (700)"
else
    print_info "Secrets directory already exists"
    chmod 700 "$SECRETS_DIR"  # Ensure secure permissions
fi

# Function to create a secret file
create_secret() {
    local secret_name=$1
    local description=$2
    local file_path="$SECRETS_DIR/${secret_name}.txt"
    
    if [ -f "$file_path" ]; then
        print_warning "Secret file $secret_name already exists"
        read -p "Do you want to overwrite it? (y/N): " -n 1 -r
        echo
        if [[ ! $REPLY =~ ^[Yy]$ ]]; then
            return 0
        fi
    fi
    
    print_info "Setting up: $description"
    
    # Use secure input method
    echo -n "Enter $description: "
    read -s secret_value
    echo
    
    if [ -z "$secret_value" ]; then
        print_error "Secret cannot be empty!"
        return 1
    fi
    
    # Write secret to file with secure permissions
    echo -n "$secret_value" > "$file_path"
    chmod 600 "$file_path"  # Only owner can read/write
    print_success "Secret $secret_name saved securely"
}

# Function to generate a secure secret
generate_secure_secret() {
    local secret_name=$1
    local length=${2:-32}
    local file_path="$SECRETS_DIR/${secret_name}.txt"
    
    if [ -f "$file_path" ]; then
        print_warning "Secret file $secret_name already exists"
        read -p "Do you want to regenerate it? (y/N): " -n 1 -r
        echo
        if [[ ! $REPLY =~ ^[Yy]$ ]]; then
            return 0
        fi
    fi
    
    # Generate cryptographically secure random string
    if command -v openssl &> /dev/null; then
        secret_value=$(openssl rand -base64 "$length" | tr -d "=+/" | cut -c1-"$length")
    elif command -v python3 &> /dev/null; then
        secret_value=$(python3 -c "import secrets, string; print(''.join(secrets.choice(string.ascii_letters + string.digits) for _ in range($length)))")
    else
        print_error "Neither openssl nor python3 available for secure random generation"
        return 1
    fi
    
    echo -n "$secret_value" > "$file_path"
    chmod 600 "$file_path"
    print_success "Generated secure secret: $secret_name"
}

print_info "This script will help you set up Docker secrets for your bots"
print_warning "Make sure you have your bot tokens and credentials ready"
echo

# Setup secrets for each bot
print_info "Setting up Bot1 secrets..."
create_secret "bot1_discord_token" "Bot1 Discord Token"
create_secret "bot1_database_url" "Bot1 Database URL (full connection string)"
create_secret "bot1_dashboard_password" "Bot1 Dashboard Password"
generate_secure_secret "bot1_flask_secret" 64

echo

print_info "Setting up Bot2 secrets..."
create_secret "bot2_discord_token" "Bot2 Discord Token"

echo

print_info "Setting up Bot3 secrets..."
create_secret "bot3_discord_token" "Bot3 Discord Token"

echo

print_info "Setting up Bot4 secrets..."
create_secret "bot4_discord_token" "Bot4 Discord Token"

echo

print_info "Setting up GizBot secrets..."
create_secret "gizbot_discord_token" "GizBot Discord Token"

echo

print_info "Setting up Viluna secrets..."
create_secret "viluna_discord_token" "Viluna Discord Token"

echo

print_info "Setting up Solstice secrets..."
create_secret "solstice_discord_token" "Solstice Discord Token"

echo

print_info "Setting up shared secrets..."
create_secret "error_webhook_url" "Error Webhook URL (optional, press Enter to skip)"

echo

# Set up .env file for non-sensitive variables
print_info "Creating secure .env file for non-sensitive variables..."
cat > .env.docker << 'EOF'
# Docker Compose Environment Variables (NON-SENSITIVE ONLY)
# Secrets are handled separately via Docker secrets

# Logging configuration
LOG_LEVEL=INFO
PYTHONUNBUFFERED=1
PYTHONDONTWRITEBYTECODE=1

# Resource limits (adjust as needed)
DEFAULT_CPU_LIMIT=0.5
DEFAULT_MEMORY_LIMIT=512M

# Network configuration
COMPOSE_PROJECT_NAME=pebbies_bots

# Development mode (set to false for production)
DEVELOPMENT_MODE=false

# Health check intervals
HEALTH_CHECK_INTERVAL=30s
HEALTH_CHECK_TIMEOUT=10s
HEALTH_CHECK_RETRIES=3
EOF

chmod 644 .env.docker
print_success "Created .env.docker with non-sensitive configuration"

# Verify secrets directory
print_info "Verifying secrets directory..."
echo "Secrets directory permissions: $(stat -c %a "$SECRETS_DIR" 2>/dev/null || stat -f %A "$SECRETS_DIR")"
echo "Secret files created:"
ls -la "$SECRETS_DIR"/ | while read line; do
    print_info "  $line"
done

echo

# Security recommendations
print_warning "SECURITY RECOMMENDATIONS:"
echo "=========================="
echo "1. 🔒 The secrets/ directory is set to 700 (owner-only access)"
echo "2. 🔒 Each secret file is set to 600 (owner read/write only)"
echo "3. 🚫 Never commit the secrets/ directory to version control"
echo "4. 🔄 Rotate secrets regularly (at least monthly)"
echo "5. 📝 Use different credentials for each environment (dev/staging/prod)"
echo "6. 🗑️  Securely delete old secret files after rotation"

echo

# Add secrets to gitignore
if [ -f .gitignore ]; then
    if ! grep -q "secrets/" .gitignore; then
        echo "" >> .gitignore
        echo "# Docker secrets (NEVER COMMIT)" >> .gitignore
        echo "secrets/" >> .gitignore
        echo ".env.docker" >> .gitignore
        print_success "Added secrets/ to .gitignore"
    else
        print_info "secrets/ already in .gitignore"
    fi
else
    print_warning ".gitignore not found - consider creating one"
fi

echo

# Instructions for running
print_success "Setup complete! Next steps:"
echo "=========================="
echo "1. 🔍 Verify all secrets are correctly set:"
echo "   ls -la secrets/"
echo ""
echo "2. 🏗️  Build and start your bots securely:"
echo "   docker-compose -f docker-compose.secure.yml up --build -d"
echo ""
echo "3. 📊 Monitor your bots:"
echo "   docker-compose -f docker-compose.secure.yml logs -f"
echo ""
echo "4. 🛑 Stop your bots:"
echo "   docker-compose -f docker-compose.secure.yml down"
echo ""
echo "5. 🔄 To update secrets, edit files in secrets/ and restart:"
echo "   docker-compose -f docker-compose.secure.yml restart [service_name]"

echo
print_info "For more security information, see the Docker security documentation."
print_success "Your bots are now configured for secure deployment! 🎉"