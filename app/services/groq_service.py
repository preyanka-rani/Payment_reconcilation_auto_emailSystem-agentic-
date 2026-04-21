"""
Groq API service for LLM parsing
"""

from groq import Groq
from app.utils.config import get_settings
import json
import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)

settings = get_settings()


class GroqService:
    """Service for Groq API interactions"""

    def __init__(self):
        self.client = Groq(api_key=settings.GROQ_API_KEY)
        self.model = "mixtral-8x7b-32768"  # Fast, reliable model

    def parse_email_content(self, email_text: str) -> Dict:
        """
        Parse email content using LLM to extract payment data

        Args:
            email_text: Full email body text

        Returns:
            Parsed structured data
        """
        prompt = f"""
You are a payment reconciliation AI. Extract structured payment information from the email below.

IMPORTANT: Always return valid JSON only, no extra text.

Email Content:
{email_text}

Extract the following fields (if not found, use null):
- transaction_id: Transaction or reference number
- pay_unique_id: Payment gateway unique ID or receipt number  
- amount: Payment amount as number
- currency: Currency code (e.g., INR, USD)
- sender_name: Name of sender
- sender_email: Email of sender
- payment_method: Method of payment (credit card, bank transfer, etc.)

Return ONLY JSON like this:
{{
    "transaction_id": "...",
    "pay_unique_id": "...",
    "amount": 5000.00,
    "currency": "INR",
    "sender_name": "...",
    "sender_email": "...",
    "payment_method": "..."
}}
"""

        try:
            message = self.client.messages.create(
                model=self.model,
                max_tokens=1024,
                messages=[{"role": "user", "content": prompt}],
            )

            response_text = message.content[0].text.strip()

            # Extract JSON from response
            parsed = json.loads(response_text)
            logger.info(f"Successfully parsed email content: {parsed}")
            return parsed

        except json.JSONDecodeError as e:
            logger.error(f"JSON parsing error from Groq: {e}")
            return {"error": "Failed to parse response"}
        except Exception as e:
            logger.error(f"Error calling Groq API: {e}")
            return {"error": str(e)}

    def validate_extracted_data(self, data: Dict) -> Dict:
        """
        Validate extracted data structure

        Args:
            data: Extracted data dictionary

        Returns:
            Validation result
        """
        required_fields = ["transaction_id", "pay_unique_id", "amount"]

        validation_result = {"is_valid": True, "missing_fields": [], "errors": []}

        # Check required fields
        for field in required_fields:
            if field not in data or data[field] is None or data[field] == "":
                validation_result["missing_fields"].append(field)
                validation_result["is_valid"] = False

        # Validate amount
        if "amount" in data and data["amount"] is not None:
            try:
                amount = float(data["amount"])
                if amount <= 0:
                    validation_result["errors"].append("Amount must be greater than 0")
                    validation_result["is_valid"] = False
            except (ValueError, TypeError):
                validation_result["errors"].append("Invalid amount format")
                validation_result["is_valid"] = False

        return validation_result

    def generate_decision_reasoning(self, reconciliation_data: Dict) -> str:
        """
        Use LLM to generate human-readable reasoning for decision

        Args:
            reconciliation_data: Data from reconciliation checks

        Returns:
            Reasoning text
        """
        prompt = f"""
Based on the reconciliation data below, provide a brief 1-2 sentence explanation 
of why this decision was made.

Data:
{json.dumps(reconciliation_data, indent=2)}

Provide only the explanation, no JSON.
"""

        try:
            message = self.client.messages.create(
                model=self.model,
                max_tokens=256,
                messages=[{"role": "user", "content": prompt}],
            )

            return message.content[0].text.strip()
        except Exception as e:
            logger.error(f"Error generating reasoning: {e}")
            return "Unable to generate detailed reasoning."
