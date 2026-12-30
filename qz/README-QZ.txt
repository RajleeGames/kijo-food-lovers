KIJO FOOD LOVERS - QZ TRAY SETUP
================================
The QZ Tray client library is already included in the POS. Install/open the
QZ Tray desktop program (2.1 or 2.2, preferably current 2.2) on every checkout
computer. Use a compatible ESC/POS thermal printer, normally 80mm / 42 columns.

Place your VALID matching QZ certificate and RSA private key in this folder:
  qz/digital-certificate.txt
  qz/private-key.pem

On production, install them into /etc/kijo-food-lovers/qz/ (or set the
KIJO_QZ_CERT_PATH and KIJO_QZ_PRIVATE_KEY_PATH environment variables).
The key must be readable by the KIJO service user, not by Nginx.

Use a certificate pair you own or are authorized to use. Do not send the
private key to anyone, upload it to a browser or commit it to Git. If you
already have a trusted certificate for your existing POS that is authorized
for this deployment, copy the two matching files locally. This patch does
not contain or overwrite either of these files.

If you need a certificate, see:
  https://qz.io/docs/generate-certificate
  https://qz.io/docs/signing
For QZ Tray installation:
  https://qz.io/download/

Start KIJO. Go to Printer in the sidebar. Click Find printers / Tafuta printer,
choose your installed thermal printer, save, then Test print / Chapisha jaribio.
The printer choice is saved in the browser on that computer. If there is only
one detected named thermal/receipt printer and no selection, KIJO can pick it.
Printing never falls back to the browser print dialog. Start QZ Tray and use
localhost or HTTPS. If a print fails, fix the connection and press Print again;
the order/sale is already saved.

The server's signing endpoints use SHA512 with the hashed QZ message and accept
only named-local-printer discovery and the defined receipt job format. They do
not expose the private key. A real trusted and non-expired certificate is
required to remove QZ trust dialogs. The system's printer setup page only checks
file presence; test your actual printer to confirm the full configuration.
