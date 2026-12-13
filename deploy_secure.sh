#!/bin/bash

# Secure Docker Deployment Script for Discord Bots
# This script automates the secure deployment process

set -euo pipefail

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

print_info() { echo -e "${BLUE}ℹ️  $1${NC}"; }
print_success() { echo -e "${GREEN}✅ $1${NC}"; }
print_warning() { echo -e "${YELLOW}⚠️  $1${NC}"; }
print_error() { echo -e "${RED}❌ $1${NC}"; }

echo "🐳 Secure Discord Bot Deployment"
echo "================================"

# Check prerequisites
print_info "Checking prerequisites..."

if ! command -v docker &> /dev/null; then
    print_error "Docker is not installed or not in PATH"
    exit 1
fi

if ! command -v docker-compose &> /dev/null; then
    print_error "Docker Compose is not installed or not in PATH"
    exit 1
fi

print_success "Docker and Docker Compose are available"

# Check if secure files exist
SECURE_FILES=(
    "Dockerfile.secure"
    "docker-compose.secure.yml" 
    ".dockerignore.secure"
    "setup_docker_secrets.sh"
    "secure_credentials_loader.py"
)

MISSING_FILES=()
for file in "${SECURE_FILES[@]}"; do
    if [ ! -f "$file" ]; then
        MISSING_FILES+=("$file")
    fi
done

if [ ${#MISSING_FILES[@]} -gt 0 ]; then
    print_error "Missing secure configuration files:"
    for file in "${MISSING_FILES[@]}"; do
        echo "  - $file"
    done
    print_error "Please ensure all secure configuration files are present"
    exit 1
fi

print_success "All secure configuration files found"

# Menu for deployment options
echo ""
print_info "Deployment Options:"
echo "1. 🔧 Setup secrets and deploy (first time)"
echo "2. 🚀 Deploy with existing secrets"
echo "3. 🔄 Update and redeploy"
echo "4. 📊 Check deployment status"
echo "5. 🛑 Stop all services"
echo "6. 🗑️  Clean up (remove containers and images)"
echo ""

read -p "Enter your choice (1-6): " choice

case $choice in
    1)
        print_info "Setting up secrets and deploying for the first time..."
        
        # Setup secrets
        if [ ! -d "secrets" ]; then
            print_info "Running secrets setup..."
            ./setup_docker_secrets.sh
        else
            print_warning "Secrets directory already exists"
            read -p "Do you want to reconfigure secrets? (y/N): " -n 1 -r
            echo
            if [[ $REPLY =~ ^[Yy]$ ]]; then
                ./setup_docker_secrets.sh
            fi
        fi
        
        # Copy secure configurations
        print_info "Applying secure configurations..."
        cp Dockerfile.secure Dockerfile
        cp docker-compose.secure.yml docker-compose.yml
        cp .dockerignore.secure .dockerignore
        
        # Build and deploy
        print_info "Building containers..."
        docker-compose build --no-cache
        
        print_info "Starting services..."
        docker-compose up -d
        
        print_success "Initial deployment complete!"
        ;;
        
    2)
        print_info "Deploying with existing secrets..."
        
        # Verify secrets exist
        if [ ! -d "secrets" ] || [ -z "$(ls -A secrets/)" ]; then
            print_error "No secrets found. Please run option 1 first."
            exit 1
        fi
        
        # Apply secure configurations
        cp Dockerfile.secure Dockerfile
        cp docker-compose.secure.yml docker-compose.yml
        cp .dockerignore.secure .dockerignore
        
        # Deploy
        docker-compose build
        docker-compose up -d
        
        print_success "Deployment complete!"
        ;;
        
    3)
        print_info "Updating and redeploying..."
        
        # Pull latest changes and rebuild
        docker-compose build --no-cache
        docker-compose up -d --force-recreate
        
        print_success "Update and redeploy complete!"
        ;;
        
    4)
        print_info "Checking deployment status..."
        
        echo ""
        print_info "Container Status:"
        docker-compose ps
        
        echo ""
        print_info "Health Status:"
        for container in $(docker-compose ps -q); do
            name=$(docker inspect --format='{{.Name}}' $container | sed 's/\///')
            health=$(docker inspect --format='{{.State.Health.Status}}' $container 2>/dev/null || echo "no health check")
            echo "  $name: $health"
        done
        
        echo ""
        print_info "Resource Usage:"
        docker stats --no-stream $(docker-compose ps -q) 2>/dev/null || echo "No running containers"
        ;;
        
    5)
        print_warning "Stopping all services..."
        docker-compose down
        print_success "All services stopped"
        ;;
        
    6)
        print_warning "This will remove all containers and images. Data in volumes will be preserved."
        read -p "Are you sure you want to continue? (y/N): " -n 1 -r
        echo
        if [[ $REPLY =~ ^[Yy]$ ]]; then
            print_info "Stopping and removing containers..."
            docker-compose down --rmi all
            
            print_info "Removing unused Docker resources..."
            docker system prune -f
            
            print_success "Cleanup complete!"
        else
            print_info "Cleanup cancelled"
        fi
        ;;
        
    *)
        print_error "Invalid choice"
        exit 1
        ;;
esac

echo ""
print_info "Useful commands:"
echo "🔍 View logs: docker-compose logs -f [service_name]"
echo "📊 Monitor: docker-compose ps"
echo "🔄 Restart: docker-compose restart [service_name]"
echo "🛑 Stop: docker-compose down"
echo "📋 Shell access: docker-compose exec [service_name] /bin/bash"

echo ""
print_success "Secure deployment operations complete! 🎉"