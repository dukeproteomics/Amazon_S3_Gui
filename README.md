# S3 Backup Manager

A PyQt6 desktop GUI for managing Amazon S3 backups.

## Features
- **Dashboard** — connection status, job overview, quick stats
- **Backup Jobs** — create, edit, run, and monitor backup jobs with live log output
- **S3 Browser** — browse buckets and objects
- **Settings** — AWS credentials and region configuration
- Incremental backups (MD5 hash comparison — only uploads changed files)
- Threaded uploads (non-blocking UI with progress bar)
- Cancel running backups
- Jobs persist to `~/.config/s3_backup_manager/jobs.json`

## Setup

```bash
pip install -r requirements.txt
python main.py
```

## AWS Credentials
You can either:
1. Enter keys directly in the Settings tab
2. Leave keys blank and use AWS CLI (`aws configure`) or IAM roles

## Project Structure
```
s3_backup_manager/
├── main.py              # Entry point
├── requirements.txt
├── core/
│   ├── s3_manager.py    # S3 upload/verify logic
│   ├── backup_job.py    # Job model + persistence
│   └── settings.py      # App settings
└── ui/
    ├── main_window.py   # App shell + sidebar nav
    ├── dashboard_tab.py # Overview page
    ├── jobs_tab.py      # Job management + runner
    ├── browser_tab.py   # S3 object browser
    ├── settings_tab.py  # Credentials config
    └── styles.py        # Dark stylesheet
```

## Planned Features (coming next)
- Cleanup utility: delete local files after confirmed S3 backup
- Scheduled auto-run (daily/weekly via background thread)
- Restore files from S3
- Encrypted backups
