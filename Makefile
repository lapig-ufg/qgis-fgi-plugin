PYTHON ?= python3
QGIS_VERSION ?= 4.4.1

.PHONY: help guide test test-qgis test-installed test-upgrade package zip

help:
	@echo "make guide       Prepara o guia publicado se ainda não houver uma cópia local."
	@echo "make test        Executa os testes com o Python do QGIS."
	@echo "make test-qgis   Executa a suíte na imagem qgis/qgis da versão indicada por QGIS_VERSION."
	@echo "make test-installed   Valida o ZIP em um perfil temporário do QGIS."
	@echo "make test-upgrade PREVIOUS_ZIP=...   Valida a atualização do pacote oficial 4.0.2."
	@echo "make package     Cria o pacote de instalação em dist/."

guide:
	$(PYTHON) -B scripts/prepare_guide.py

test: guide
	QT_QPA_PLATFORM=offscreen $(PYTHON) -B -m unittest discover -s tests -v

test-qgis: guide
	docker run --rm --network none --user "$$(id -u):$$(id -g)" -e HOME=/tmp \
	  -e LANG=C.UTF-8 -e QT_QPA_PLATFORM=offscreen \
	  -e PYTHONPATH=/usr/share/qgis/python:/usr/share/qgis/python/plugins:/work \
	  -v "$(CURDIR):/work/qgis-fgi-plugin:ro" -w /work/qgis-fgi-plugin \
	  qgis/qgis:$(QGIS_VERSION) python3 -B -m unittest discover -s tests -v

test-upgrade: override UPGRADE = --upgrade-from /previous.zip
test-upgrade: override PREVIOUS_MOUNT = -v "$$(realpath -- "$(PREVIOUS_ZIP)"):/previous.zip:ro"
test-installed test-upgrade: guide
	@if [ "$@" = "test-upgrade" ] && ! test -f "$(PREVIOUS_ZIP)"; then echo "Informe o arquivo PREVIOUS_ZIP do FGI 4.0.2."; exit 1; fi
	@package=$$($(PYTHON) -B scripts/package_plugin.py) && \
	docker run --init --rm --network none --user "$$(id -u):$$(id -g)" -e LANG=C.UTF-8 -e HOME=/tmp \
	  --read-only --tmpfs /tmp:rw,nosuid,nodev,mode=1777,size=512m \
	  -v "$$package:/plugin.zip:ro" -v "$(CURDIR)/tests:/checks:ro" $(PREVIOUS_MOUNT) \
	  qgis/qgis:$(QGIS_VERSION) sh -ec 'umask 077; exec xvfb-run -a python3 -B /checks/run_installed.py /plugin.zip $(UPGRADE)'

package zip: guide
	$(PYTHON) -B scripts/package_plugin.py
