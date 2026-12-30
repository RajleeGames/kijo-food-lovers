import time
from django.core.management.base import BaseCommand
from django.db import close_old_connections, DatabaseError
from core.sms import live_ready, process_one, poll_delivery

class Command(BaseCommand):
    help='Process the durable KIJO SMS queue and poll Beem delivery reports. Never submits test/demo messages.'
    def add_arguments(self,parser):
        parser.add_argument('--watch',action='store_true')
    def handle(self,*args,**opts):
        self.stdout.write('KIJO SMS worker. Ctrl+C to stop. Live provider: '+('READY' if live_ready() else 'OFF'))
        try:
            while True:
                close_old_connections()
                try:
                    for _ in range(20):
                        if not process_one():break
                    poll_delivery(limit=5)
                except DatabaseError:
                    self.stderr.write('SMS database temporarily unavailable; no uncertain sends are retried automatically.')
                    if not opts['watch']:raise
                if not opts['watch']:break
                time.sleep(3)
        except KeyboardInterrupt:
            self.stdout.write('SMS worker stopped.')
