# Root filesystem for the NANOPlasty WSL2 distribution used by the Windows app.
# Built from the main image (Dockerfile), trimmed, then exported with `docker export`.
ARG BASE=nanoplasty:test
FROM ${BASE}

ARG VERSION=dev

# pigz speeds up reading .gz reads; build tools were only needed to install Perl modules
RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends pigz procps && \
    apt-mark manual ncbi-blast+ kalign perl libmce-perl libparallel-forkmanager-perl && \
    DEBIAN_FRONTEND=noninteractive apt-get purge -y build-essential cpanminus curl && \
    DEBIAN_FRONTEND=noninteractive apt-get autoremove -y && \
    rm -rf /var/lib/apt/lists/* /root/.cpanm /usr/share/doc /usr/share/man

COPY desktop/windows/wsl.conf /etc/wsl.conf
RUN echo "${VERSION}" > /opt/nanoplasty/VERSION && \
    rm -rf /opt/nanoplasty/.git /opt/nanoplasty/desktop /opt/nanoplasty/.github && \
    blastn -version && command -v kalign && command -v pigz && \
    perl -MMCE::Child -MMCE::Channel -MParallel::ForkManager -e 'print qq{Perl modules OK\n}' && \
    perl -c /opt/nanoplasty/NANOPlasty0.4.pl
