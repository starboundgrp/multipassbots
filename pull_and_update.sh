#!/bin/bash

echo "----------------------------------------------"
echo "📥 Starting Pull and Auto-Deploy..."
echo "----------------------------------------------"

# 1. Pull latest code from GitHub
echo "📥 Pulling latest code from GitHub..."
git pull origin main

if [ $? -eq 0 ]; then
    echo "✅ Successfully pulled changes!"
    echo "----------------------------------------------"
    echo "🛠️ Rebuilding and restarting Docker containers locally..."
    echo "----------------------------------------------"
    
    # 2. Rebuild and restart docker compose
    docker compose down
    docker compose up -d --build
    
    echo "----------------------------------------------"
    echo "✨ Update complete! Your bots are up-to-date."
    echo "----------------------------------------------"
else
    echo "❌ Git pull failed. Please check your internet connection or git status."
fi
