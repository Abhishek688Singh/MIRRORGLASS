savedcmd_mirrorcam.mod := printf '%s\n'   mirrorcam.o | awk '!x[$$0]++ { print("./"$$0) }' > mirrorcam.mod
