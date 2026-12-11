"""Supported categories and routing for the local service desk."""

CATEGORY_DESCRIPTIONS = {
    "account_access": "Work login, password, MFA, or an account lockout.",
    "vpn_connectivity": "VPN connection or disconnection problems.",
    "software_startup": "An application fails to open or crashes during startup.",
    "new_user_onboarding": "A new employee needs access or equipment for their role.",
    "wifi_connectivity": "Wi-Fi connectivity or unreliable wireless internet without a VPN-specific symptom.",
    "email_calendar": "Work mail delivery, calendar synchronization, or related issues after signing in.",
    "printer_scanner": "Printing, scanning, print queues, or printer error messages.",
    "hardware_peripherals": "Malfunctioning or damaged work devices, displays, docks, or peripherals.",
    "software_request": "A request to install or obtain approval for managed software.",
    "suspected_security": "Suspected phishing, an unexpected MFA prompt, or a lost work device.",
    "other_unclear": "Unknown scope, insufficient information, or multiple unrelated problems.",
}

CATEGORY_QUEUES = {
    "account_access": "Identity and Access",
    "new_user_onboarding": "Identity and Access",
    "suspected_security": "Security",
    "printer_scanner": "Endpoint Support",
    "hardware_peripherals": "Endpoint Support",
    "software_request": "Endpoint Support",
    "vpn_connectivity": "Infrastructure and Applications",
    "software_startup": "Infrastructure and Applications",
    "wifi_connectivity": "Infrastructure and Applications",
    "email_calendar": "Infrastructure and Applications",
    "other_unclear": "Service Desk",
}

DIRECT_CATEGORIES = {
    "New user onboarding": "new_user_onboarding",
    "Suspicious activity": "suspected_security",
    "Software request": "software_request",
}

REVIEW_ONLY = {"other_unclear", *DIRECT_CATEGORIES.values()}

TICKET_PROMPTS = {
    "Account access": ("Locked out of work account", "Identify the affected service and error. Omit passwords and security codes."),
    "VPN": ("VPN disconnects after sign-in", "Describe when the VPN fails, the error code, and what you already tried."),
    "Software": ("Inventory app crashes on startup", "Include the app name, startup symptom, and any recent updates."),
    "Wi-Fi": ("Laptop keeps losing Wi-Fi", "Include the affected location and whether other devices have the same issue."),
    "Email or calendar": ("Work calendar is not updating", "Include the affected client, when it started, and any visible error."),
    "Printer or scanner": ("Office printer reports a paper jam", "Include the printer location, display message, and whether colleagues are affected."),
    "Hardware or peripherals": ("Dock no longer detects external monitor", "Include the affected device and symptom. Mention visible damage."),
    "Software request": ("Request approved drawing software", "Include the application, work purpose, and whether a license is needed."),
    "New user onboarding": ("Set up access for a new starter", "Add setup instructions or timing constraints for IT."),
    "Suspicious activity": ("Unexpected work MFA prompt", "Give a short description. Omit links, attachment contents, passwords, and codes. Contact your organization's official security channel."),
    "Other": ("Describe the issue in a few words", "Include what you expected, what happened, and what you already tried."),
}
