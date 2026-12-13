#!/bin/bash

echo "----------------------------------------------"
echo "🚀 Starting Secure Push and Auto-Deploy..."
echo "----------------------------------------------"

# 1. Push code to GitHub
echo "📤 Pushing code to GitHub..."
git push origin main

if [ $? -eq 0 ]; then
    echo "✅ Successfully pushed to GitHub!"
    echo "----------------------------------------------"
    echo "🛠️ Instantly rebuilding and restarting Docker containers locally..."
    echo "----------------------------------------------"
    
    # 2. Rebuild and restart docker compose
    docker compose down
    docker compose up -d --build
    
    echo "----------------------------------------------"
    echo "✨ Auto-deploy complete! Your bots are up-to-date."
    echo "----------------------------------------------"
else
    echo "❌ Git push failed. Local deployment aborted to keep files in sync."
fi
