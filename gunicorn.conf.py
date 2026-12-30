"""Gunicorn sozlamalari: buyruqda ko‘rsatilmasa ham shu fayl o‘zi o‘qiladi."""
workers = 2
threads = 2
timeout = 90            # og‘ir so‘rov (Excel yuklash) uzilib qolmasin
graceful_timeout = 30
keepalive = 5
max_requests = 800      # xotira asta to‘lib qolmasligi uchun ishchi jarayon vaqti-vaqti bilan yangilanadi
max_requests_jitter = 80
accesslog = None
errorlog = "-"
