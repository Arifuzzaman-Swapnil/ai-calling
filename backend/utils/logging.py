import logging
import json
from datetime import datetime
import traceback

class JSONFormatter(logging.Formatter):
    """
    Structured JSON logger for production.
    Captures standard fields and any custom fields (tenant_id, lead_id, call_sid) attached to log records.
    """
    def format(self, record):
        log_data = {
            "timestamp": datetime.fromtimestamp(record.created).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        
        # Inject custom contextual fields if they exist
        for field in ["tenant_id", "lead_id", "call_sid", "request_id", "provider", "job_id"]:
            if hasattr(record, field):
                log_data[field] = getattr(record, field)
                
        if record.exc_info:
            log_data["exception"] = self.formatException(record.exc_info)
            
        return json.dumps(log_data)
