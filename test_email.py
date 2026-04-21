"""
Test Email Sending for Mutation Payment Reconciliation System

Usage: python test_email.py
"""

import asyncio
import json
from datetime import datetime
from app.services.email_send import EmailSendService
from app.utils.config import get_settings

# Sample payment data for testing
TEST_PAYMENT_DATA = {
    "from_email": "client@example.com",
    "transaction_id": "DD22PUI4J6",
    "pay_unique_id": "7611998191",
    "amount": "5000.00",
    "currency": "INR",
    "decision": "SUCCESS",
    "decision_reason": "All verification steps passed: challan found, payment verified, dates matched",
}


def test_success_email():
    """Test SUCCESS decision email"""
    print("=" * 60)
    print("TEST 1: SUCCESS Decision Email")
    print("=" * 60)

    feedback_data = {
        "recipient_email": TEST_PAYMENT_DATA["from_email"],
        "transaction_id": TEST_PAYMENT_DATA["transaction_id"],
        "pay_unique_id": TEST_PAYMENT_DATA["pay_unique_id"],
        "amount": TEST_PAYMENT_DATA["amount"],
        "currency": TEST_PAYMENT_DATA["currency"],
        "decision": "SUCCESS",
        "decision_reason": TEST_PAYMENT_DATA["decision_reason"],
        "timestamp": datetime.now().isoformat(),
        "log_id": 1,
        "biller_name": "Ministry Of Land E-Mutation",
    }

    print(f"\n📧 Sending SUCCESS email to: {feedback_data['recipient_email']}")
    print(f"📋 Transaction ID: {feedback_data['transaction_id']}")
    print(f"💰 Amount: {feedback_data['amount']} {feedback_data['currency']}")

    try:
        service = EmailSendService()
        subject = f"Payment Verified Successfully - Transaction {feedback_data['transaction_id']}"
        service.send_sync(
            recipient_email=feedback_data["recipient_email"],
            subject=subject,
            feedback_data=feedback_data,
        )
        print("\n✅ SUCCESS: Email sent successfully!")
        return True
    except Exception as e:
        print(f"\n❌ FAILED: {str(e)}")
        return False


def test_failed_email():
    """Test FAILED decision email"""
    print("\n" + "=" * 60)
    print("TEST 2: FAILED Decision Email")
    print("=" * 60)

    feedback_data = {
        "recipient_email": TEST_PAYMENT_DATA["from_email"],
        "transaction_id": TEST_PAYMENT_DATA["transaction_id"],
        "pay_unique_id": TEST_PAYMENT_DATA["pay_unique_id"],
        "amount": TEST_PAYMENT_DATA["amount"],
        "currency": TEST_PAYMENT_DATA["currency"],
        "decision": "FAILED",
        "decision_reason": "Payment record not found in pg_service database",
        "timestamp": datetime.now().isoformat(),
        "log_id": 2,
        "biller_name": "Ministry Of Land E-Mutation",
    }

    print(f"\n📧 Sending FAILED email to: {feedback_data['recipient_email']}")
    print(f"📋 Transaction ID: {feedback_data['transaction_id']}")
    print(f"⚠️  Reason: {feedback_data['decision_reason']}")

    try:
        service = EmailSendService()
        subject = f"Payment Verification Failed - Action Required"
        service.send_sync(
            recipient_email=feedback_data["recipient_email"],
            subject=subject,
            feedback_data=feedback_data,
        )
        print("\n✅ SUCCESS: Email sent successfully!")
        return True
    except Exception as e:
        print(f"\n❌ FAILED: {str(e)}")
        return False


def test_hold_email():
    """Test HOLD decision email"""
    print("\n" + "=" * 60)
    print("TEST 3: HOLD Decision Email")
    print("=" * 60)

    feedback_data = {
        "recipient_email": TEST_PAYMENT_DATA["from_email"],
        "transaction_id": TEST_PAYMENT_DATA["transaction_id"],
        "pay_unique_id": TEST_PAYMENT_DATA["pay_unique_id"],
        "amount": TEST_PAYMENT_DATA["amount"],
        "currency": TEST_PAYMENT_DATA["currency"],
        "decision": "HOLD",
        "decision_reason": "Payment status mismatch between pg_service and divisional database. Requires manual verification.",
        "timestamp": datetime.now().isoformat(),
        "log_id": 3,
        "biller_name": "Ministry Of Land E-Mutation",
    }

    print(f"\n📧 Sending HOLD email to: {feedback_data['recipient_email']}")
    print(f"📋 Transaction ID: {feedback_data['transaction_id']}")
    print(f"⏳ Status: Pending manual review")

    try:
        service = EmailSendService()
        subject = f"Payment Requires Manual Review - {feedback_data['transaction_id']}"
        service.send_sync(
            recipient_email=feedback_data["recipient_email"],
            subject=subject,
            feedback_data=feedback_data,
        )
        print("\n✅ SUCCESS: Email sent successfully!")
        return True
    except Exception as e:
        print(f"\n❌ FAILED: {str(e)}")
        return False


def test_duplicate_email():
    """Test DUPLICATE decision email"""
    print("\n" + "=" * 60)
    print("TEST 4: DUPLICATE Payment Email")
    print("=" * 60)

    feedback_data = {
        "recipient_email": TEST_PAYMENT_DATA["from_email"],
        "transaction_id": TEST_PAYMENT_DATA["transaction_id"],
        "pay_unique_id": TEST_PAYMENT_DATA["pay_unique_id"],
        "amount": TEST_PAYMENT_DATA["amount"],
        "currency": TEST_PAYMENT_DATA["currency"],
        "decision": "DUPLICATE",
        "decision_reason": "Multiple payment entries found with same payment_id. Flagged for refund processing.",
        "timestamp": datetime.now().isoformat(),
        "log_id": 4,
        "biller_name": "Ministry Of Land E-Mutation",
    }

    print(f"\n📧 Sending DUPLICATE email to: {feedback_data['recipient_email']}")
    print(f"📋 Payment ID: {feedback_data['pay_unique_id']}")
    print(f"⚠️  Reason: Multiple entries detected")

    try:
        service = EmailSendService()
        subject = f"Duplicate Payment Detected - {feedback_data['pay_unique_id']}"
        service.send_sync(
            recipient_email=feedback_data["recipient_email"],
            subject=subject,
            feedback_data=feedback_data,
        )
        print("\n✅ SUCCESS: Email sent successfully!")
        return True
    except Exception as e:
        print(f"\n❌ FAILED: {str(e)}")
        return False


def main():
    """Run all tests"""
    settings = get_settings()

    print("\n")
    print("╔" + "=" * 58 + "╗")
    print("║" + " " * 58 + "║")
    print("║  🧪 MUTATION PAYMENT RECONCILIATION - EMAIL TEST SUITE  ║")
    print("║" + " " * 58 + "║")
    print("╚" + "=" * 58 + "╝")

    print(f"\n📧 Email Configuration:")
    print(f"   From: {settings.SMTP_EMAIL}")
    print(f"   Server: {settings.SMTP_SERVER}:{settings.SMTP_PORT}")
    print(f"   Status: ✅ Ready\n")

    results = {"SUCCESS": False, "FAILED": False, "HOLD": False, "DUPLICATE": False}

    # Run tests
    results["SUCCESS"] = test_success_email()
    input("\n⏸️  Press Enter to continue to next test...")

    results["FAILED"] = test_failed_email()
    input("\n⏸️  Press Enter to continue to next test...")

    results["HOLD"] = test_hold_email()
    input("\n⏸️  Press Enter to continue to next test...")

    results["DUPLICATE"] = test_duplicate_email()

    # Summary
    print("\n" + "=" * 60)
    print("📊 TEST SUMMARY")
    print("=" * 60)

    passed = sum(1 for v in results.values() if v)
    total = len(results)

    for decision, result in results.items():
        status = "✅ PASS" if result else "❌ FAIL"
        print(f"{decision:12} {status}")

    print("-" * 60)
    print(f"Total: {passed}/{total} tests passed")

    if passed == total:
        print("\n🎉 All tests passed! Email system is working correctly.")
    else:
        print(
            f"\n⚠️  {total - passed} test(s) failed. Check configuration and try again."
        )

    return passed == total


if __name__ == "__main__":
    success = main()
    exit(0 if success else 1)
