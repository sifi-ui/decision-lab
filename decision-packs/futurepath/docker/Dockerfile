FROM python:3.11-slim

WORKDIR /workspace

COPY requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# FuturePath library: lab (evaluate, hill-climb, check-case), renderer, bundled benchmark data
COPY futurepath_lib/ /opt/futurepath_lib/
ENV PYTHONPATH="/opt"

# Fail the build early if the library or extractors are broken
RUN python -c "import pypdf, docx, openpyxl; print('extractors OK')"
RUN python -m futurepath_lib.lab vocab > /dev/null && echo "futurepath_lib OK"

CMD ["/bin/bash"]
