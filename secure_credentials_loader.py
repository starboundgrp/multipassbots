"""
Secure credentials loader for reading from secrets.
"""
import os
import logging

logger = logging.getLogger(__name__)

def get_secure_credentials(bot_name, keys):
    """Load credentials from environment or secrets files."""
    creds = {}
    
    for key in keys:
        env_key = f"{bot_name}_{key}".upper()
        
        # Try to read from environment first
        if env_key in os.environ:
            creds[key] = os.environ[env_key]
        # Try to read from secrets file
        elif os.path.exists(f'/run/secrets/{env_key.lower()}'):
            with open(f'/run/secrets/{env_key.lower()}', 'r') as f:
                creds[key] = f.read().strip()
        else:
            logger.warning(f"Credential {env_key} not found")
    
    return creds

def setup_secure_logging():
    """Setup secure logging."""
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
    )
