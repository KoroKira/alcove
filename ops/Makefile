# Alcove IaC entry points (issue #266). Thin wrappers over alcove-ops.sh;
# configuration in alcove-ops.conf / environment. Guide: docs/IAC_EXPLOITATION.md
OPS := ./alcove-ops.sh
IMAGE ?=

.PHONY: plan check converge install harden backup supervision update rollback status test
plan:        ; $(OPS) plan
check:       ; $(OPS) converge --check
converge:    ; $(OPS) converge
install:     ; $(OPS) install
harden:      ; $(OPS) harden --apply
backup:      ; $(OPS) backup --verify
supervision: ; $(OPS) supervision
update:      ; $(OPS) update --image "$(IMAGE)"
rollback:    ; $(OPS) rollback --image "$(IMAGE)"
status:      ; $(OPS) status
test:        ; sh ./test-ops.sh
