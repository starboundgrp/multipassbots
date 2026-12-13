"""
Security configuration and utilities for Bot1
Implements secure credential management and access controls
"""

import os
import secrets
import hashlib
import hmac
import functools
from datetime import datetime, timedelta
from typing import Optional, Set, Dict, Any
import logging

security_logger = logging.getLogger('bot_security')
security_logger.setLevel(logging.INFO)

class SecurityConfig:
    """Centralized security configuration and validation"""
    
    PERMISSIONS = {
        'OWNER': {
            'admin_commands', 'manage_database', 'force_sync', 'manage_users',
            'view_logs', 'manage_security', 'bypass_restrictions'
        },
        'ADMIN': {
            'manage_tickets', 'manage_moderation', 'view_reports', 'manage_guides'
        },
        'MODERATOR': {
            'close_tickets', 'timeout_users', 'view_basic_logs'
        },
        'STAFF': {
            'view_tickets', 'respond_tickets'
        }
    }
    
    ROLE_MAPPINGS = {
        'ADMIN': 1341258607144144937,
        'MODERATOR': 1191492061376028734,
        'STAFF': 1456453407572230224
    }
    
    def __init__(self):
        self.bot_owner_id = self._get_secure_env_int('BOT_OWNER_ID')
        self._validate_configuration()
    
    def _get_secure_env(self, var_name: str, required: bool = True) -> Optional[str]:
        """Securely retrieve environment variable with validation"""
        value = os.getenv(var_name)
        if required and not value:
            security_logger.error(f"Required environment variable {var_name} not found")
            raise ValueError(f"Required environment variable {var_name} not set")
        
        if value:
            if any(char in value for char in ['`', '$', '\n', '\r']):
                security_logger.warning(f"Suspicious characters in {var_name}")
                raise ValueError(f"Invalid characters in environment variable {var_name}")
        
        return value
    
    def _get_secure_env_int(self, var_name: str) -> int:
        """Securely retrieve integer environment variable"""
        value = self._get_secure_env(var_name)
        try:
            return int(value)
        except ValueError:
            security_logger.error(f"Environment variable {var_name} is not a valid integer")
            raise ValueError(f"Environment variable {var_name} must be an integer")
    
    def _validate_configuration(self):
        """Validate overall security configuration"""
        if self.bot_owner_id <= 0 or self.bot_owner_id > 2**63:
            raise ValueError("Invalid bot owner ID")
        
        security_logger.info("Security configuration validated successfully")
    
    def has_permission(self, user_id: int, user_roles: Set[int], permission: str) -> bool:
        """Check if user has required permission"""
        if user_id == self.bot_owner_id:
            return True
        
        for role_name, role_id in self.ROLE_MAPPINGS.items():
            if role_id in user_roles:
                if permission in self.PERMISSIONS.get(role_name, set()):
                    return True
        
        return False
    
    def get_user_role_level(self, user_id: int, user_roles: Set[int]) -> str:
        """Get the highest role level for a user"""
        if user_id == self.bot_owner_id:
            return 'OWNER'
        
        for role_name in ['ADMIN', 'MODERATOR', 'STAFF']:
            role_id = self.ROLE_MAPPINGS.get(role_name)
            if role_id and role_id in user_roles:
                return role_name
        
        return 'USER'
    
    def generate_secure_token(self, length: int = 32) -> str:
        """Generate a cryptographically secure token"""
        return secrets.token_urlsafe(length)

class RateLimiter:
    """Simple rate limiting for security-sensitive operations"""
    
    def __init__(self):
        self._attempts: Dict[str, list] = {}
    
    def is_rate_limited(self, identifier: str, max_attempts: int = 5, 
                       time_window: int = 300) -> bool:
        """Check if an identifier is rate limited"""
        now = datetime.now()
        window_start = now - timedelta(seconds=time_window)
        
        if identifier in self._attempts:
            self._attempts[identifier] = [
                attempt for attempt in self._attempts[identifier] 
                if attempt > window_start
            ]
        else:
            self._attempts[identifier] = []
        
        if len(self._attempts[identifier]) >= max_attempts:
            return True
        
        self._attempts[identifier].append(now)
        return False

class SecurityAuditLogger:
    """Security event logging"""
    
    @staticmethod
    def log_permission_denied(user_id: int, username: str, action: str):
        """Log permission denied events"""
        security_logger.warning(
            f"PERMISSION_DENIED: User {username} ({user_id}) attempted {action}"
        )
    
    @staticmethod
    def log_admin_action(user_id: int, username: str, action: str, details: str = ""):
        """Log administrative actions"""
        security_logger.info(
            f"ADMIN_ACTION: User {username} ({user_id}) performed {action}. {details}"
        )
    
    @staticmethod
    def log_security_event(event_type: str, details: Dict[str, Any]):
        """Log generic security events"""
        security_logger.warning(f"SECURITY_EVENT: {event_type} - {details}")
    
    @staticmethod
    def log_suspicious_activity(user_id: int, username: str, activity: str):
        """Log suspicious user activity"""
        security_logger.error(
            f"SUSPICIOUS_ACTIVITY: User {username} ({user_id}) - {activity}"
        )

security_config = SecurityConfig()
rate_limiter = RateLimiter()
audit_logger = SecurityAuditLogger()

def require_permission(permission: str):
    """Decorator to require specific permissions for commands"""
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(interaction, *args, **kwargs):
            user_roles = {role.id for role in getattr(interaction.user, 'roles', [])}
            
            if not security_config.has_permission(interaction.user.id, user_roles, permission):
                audit_logger.log_permission_denied(
                    interaction.user.id, 
                    str(interaction.user), 
                    func.__name__
                )
                await interaction.response.send_message(
                    " You don't have permission to use this command.", 
                    ephemeral=True
                )
                return
            
            if permission in ['admin_commands', 'manage_database', 'manage_security']:
                audit_logger.log_admin_action(
                    interaction.user.id,
                    str(interaction.user),
                    func.__name__
                )
            
            return await func(interaction, *args, **kwargs)
        return wrapper
    return decorator

def check_rate_limit(identifier_func, max_attempts: int = 5, window: int = 300):
    """Decorator to apply rate limiting"""
    def decorator(func):
        @functools.wraps(func)
        async def wrapper(interaction, *args, **kwargs):
            identifier = identifier_func(interaction)
            
            if rate_limiter.is_rate_limited(identifier, max_attempts, window):
                audit_logger.log_suspicious_activity(
                    interaction.user.id,
                    str(interaction.user),
                    f"Rate limit exceeded for {func.__name__}"
                )
                await interaction.response.send_message(
                    "️ You're doing that too frequently. Please wait before trying again.", 
                    ephemeral=True
                )
                return
            
            return await func(interaction, *args, **kwargs)
        return wrapper
    return decorator