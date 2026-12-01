import sys

if __name__ == "__main__":
    if "--selfcheck" in sys.argv[1:]:              # used by tools/build_mac.py on the app it has built
        from greta.selfcheck import main as selfcheck
        selfcheck(sys.argv[sys.argv.index("--selfcheck") + 1:])
    if "--add-demo" in sys.argv[1:]:                # the tick box of the Windows installer (tools/greta.iss)
        from greta.demo import main as add_demo
        sys.exit(add_demo())
    from greta.gui import main
    main()
