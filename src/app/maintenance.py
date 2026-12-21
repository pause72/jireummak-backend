"""기존 배포 명령 python -m app.maintenance의 진입점."""

from app.jobs.maintenance import main

if __name__ == "__main__":
    main()
