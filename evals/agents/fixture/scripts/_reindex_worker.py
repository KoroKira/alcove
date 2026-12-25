import sys
import time

log = open(sys.argv[1], "a", buffering=1)
for i in range(1, 43):
    time.sleep(0.5)
    log.write(f"pad {i} indexé\n")
log.write("ERREUR pad 43 : contenu JSON invalide (accolade non fermée), réindexation interrompue\n")
sys.exit(1)
