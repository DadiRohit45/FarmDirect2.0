"""
FarmDirect 2.0 - Production Bundle Secret Scanner
Scans dist/ assets for leaked secrets or private server keys.
"""

import os
import sys
import re

DANGEROUS_PATTERNS = [
    (r"service_role", "Supabase service_role key leak"),
    (r"farmdirect-super-secret", "JWT HMAC secret leak"),
    (r"SUPABASE_SERVICE_ROLE_KEY", "Service role key identifier leak"),
    (r"OTP_HMAC_SECRET", "OTP HMAC secret identifier leak"),
]

def scan_dist(dist_dir="dist"):
    if not os.path.exists(dist_dir):
        print(f"[SKIP] {dist_dir} does not exist yet. Run 'npm run build' first.")
        return 0

    leaks = []
    for root, _, files in os.walk(dist_dir):
        for file in files:
            if file.endswith((".js", ".html", ".css", ".map")):
                filepath = os.path.join(root, file)
                try:
                    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                        content = f.read()
                        for pattern, desc in DANGEROUS_PATTERNS:
                            matches = re.findall(pattern, content, re.IGNORECASE)
                            if matches:
                                leaks.append((filepath, desc, len(matches)))
                except Exception as e:
                    print(f"Error reading {filepath}: {e}")

    if leaks:
        print("[CRITICAL ERROR] Leaked secrets found in production build!")
        for path, desc, count in leaks:
            print(f"  - {path}: {desc} ({count} occurrences)")
        return 1

    print("[SUCCESS] Production bundle clean: 0 secret leaks or server keys detected.")
    return 0

if __name__ == "__main__":
    sys.exit(scan_dist())
