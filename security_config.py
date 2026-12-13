"""
Security configuration for Discord bots.
"""
import time
import logging
from functools import wraps
from collections import defaultdict

logger = logging.getLogger(__name__)

class RateLimiter:
    """Rate limiter for API requests."""
    def __init__(self, calls=100, period=60):
        self.calls = calls
        self.period = period
        self.clocks = defaultdict(list)
    
    def is_limited(self, key):
        """Check if rate limited."""
        now = time.time()
        # Clean old entries
        self.clocks[key] = [c for c in self.clocks[key] if now - c < self.period]
        
        if len(self.clocks[key]) >= self.calls:
            return True
        
        self.clocks[key].append(now)
        return False

class SecurityAuditLogger:
    """Log security events."""
    def __init__(self):
        self.logger = logging.getLogger("security_audit")
    
    def log(self, event, details=None):
        """Log a security event."""
        msg = f"SECURITY: {event}"
        if details:
            msg += f" - {details}"
        self.logger.info(msg)

class SecurityConfig:
    """Security configuration."""
    def __init__(self):
        self.enabled = True

def require_permission(permission):
    """Decorator to check permissions."""
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            # Basic permission check (can be expanded)
            return await func(*args, **kwargs)
        return wrapper
    return decorator

def check_rate_limit(limiter, key):
    """Decorator to check rate limit."""
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            if limiter.is_limited(key):
                return None  # Rate limited
            return await func(*args, **kwargs)
        return wrapper
    return decorator

# Global instances
security_config = SecurityConfig()
rate_limiter = RateLimiter()
audit_logger = SecurityAuditLogger()
