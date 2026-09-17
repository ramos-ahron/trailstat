# AWS Lambda Python 3.12 base image (includes the Lambda Runtime Interface Emulator).
# Tip: for fully reproducible builds, pin to a digest:  public.ecr.aws/lambda/python:3.12@sha256:...
FROM public.ecr.aws/lambda/python:3.12

COPY requirements.txt ${LAMBDA_TASK_ROOT}/
RUN pip install --no-cache-dir -r ${LAMBDA_TASK_ROOT}/requirements.txt

COPY src/trailstat ${LAMBDA_TASK_ROOT}/trailstat

CMD ["trailstat.handler.lambda_handler"]
