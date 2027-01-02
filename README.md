<img src="icon.png" align="right" width="72" alt="">

# Fast Grid Inspection (FGI) para QGIS

O FGI ajuda a produzir e revisar amostras de referência de uso e cobertura da terra. No QGIS, você pode classificar **células, pontos ou áreas** e comparar imagens de diferentes fontes e datas. Cada amostra guarda uma classificação por fonte, o que permite localizar divergências sem perder as interpretações originais.

**[Baixar o FGI 5.0.0 (ZIP)](https://github.com/lapig-ufg/qgis-fgi-plugin/releases/download/v5.0.0/qgis-fgi-plugin-5.0.0.zip)** · [Notas da versão](https://github.com/lapig-ufg/qgis-fgi-plugin/releases/tag/v5.0.0) · [Mapa dos fluxos](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#mapa/tiles) · [Vídeos](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#videos/tiles)

**Guia do intérprete** · [Português](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt) · [English](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=en) · [Español](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=es) · [Français](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=fr)

## Instalação

O FGI 5.0.0 é compatível com o **QGIS 3.44 e a série 4.x**. O processamento local usa GDAL e NumPy no ambiente Python do QGIS.

1. Abra **Complementos → Gerenciar e instalar complementos** e procure por **Fast Grid Inspection**. Se o [catálogo do QGIS](https://plugins.qgis.org/plugins/qgis-fgi-plugin/) oferecer a versão 5.0.0, instale-a diretamente.
2. Se a versão ainda não aparecer, baixe o ZIP de instalação no início desta página. Em **Instalar a partir do ZIP**, selecione `qgis-fgi-plugin-5.0.0.zip` sem descompactá-lo. Os arquivos *Source code* do GitHub não incluem o guia do intérprete.
3. Ative o complemento e clique no ícone do FGI. Ao abrir o FGI pela primeira vez em cada perfil do QGIS, selecione **Abrir guia completo** ou **Continuar** na janela de novidades.

Para consultar o guia sem conexão, abra **Campanha → Sobre o FGI → Documentação**. Ele acompanha o complemento e abre no navegador com o idioma e o tema do painel. Os vídeos e os serviços remotos de imagens e metadados exigem conexão.

## Escolha do método de inspeção

Cada link abre o tutorial do método, da preparação dos dados à exportação.

| Unidade | Quando usar | Métodos |
| --- | --- | --- |
| **Células** | Classificar várias células de uma região em um gesto ou examinar uma célula por vez. | [Grade por tile](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/tiles/1) · [Célula a célula](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/grid/1) · [Importar células](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/cells/1) |
| **Pontos** | Interpretar posições sorteadas, distribuídas em uma grade ou escolhidas no mapa. | [Aleatória](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/random/1) · [Grade regular](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/regular/1) · [Importar pontos](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/points/1) · [Inserção manual](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/pin/1) |
| **Áreas** | Delimitar polígonos sobre um raster ou aproveitar limites existentes. Na seleção assistida, ajuste a tolerância e divida ou una segmentos. | [Seleção assistida](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/segment/1) · [Desenho manual](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/draw/1) · [Importar polígonos](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/areas/1) |

## Primeira campanha com uma grade por tile

O **tile** é a região pela qual você navega. A **célula** é a unidade que recebe a classe. Se um traço cobrir 30 células, o FGI grava 30 classificações na fonte ativa, uma para cada célula.

1. Em **Campanha → Nova campanha**, informe o nome da campanha e o intérprete. Escolha **Células → Grade por tile · seleção em lote**.
2. Em **Polígonos dos tiles**, mantenha o arquivo de exemplo `default_tiles.gpkg` ou escolha seu GeoPackage e a camada de polígonos. Para testar com células de 10 m, use um sistema de referência de coordenadas (SRC) projetado em metros e defina **Lado da célula** como `10`.
3. Em **Fontes de imagem**, mantenha pelo menos uma fonte obrigatória. Em **Classes e atalhos**, confira os códigos, as cores e as teclas. Selecione **Criar campanha** e salve o arquivo `.fgi`.
4. Confira a fonte ativa. Com as classes padrão, pressione `1` para selecionar **Pastagem cultivada**. Em **Traço livre**, arraste sobre a grade e solte o botão para gravar. Use **Mão livre** para contornar uma área, **Retângulo** para enquadrá-la ou **Raio** para selecionar um círculo.
5. Ao trocar de fonte, confira a imagem e selecione a classe novamente. Em **Campanha → Preferências do intérprete**, ajuste as favoritas, os atalhos, o avanço automático e a pausa na troca de fonte.

[![Prévia do traço livre no tile 9602. O painel indica 337 células no traço e um raio de 18 metros.](https://lapig-ufg.github.io/qgis-fgi-plugin/assets/screens/pt/paint.webp)](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/tiles/4)

*Exercício do guia com o mapa de classes de 2019 do tile 9602. A legenda e a grade são próprias desse exemplo.*

### Atalhos durante a inspeção

| Tecla | Ação |
| --- | --- |
| Letra ou número da classe | Na grade por tile, ativa a classe para pintar. Nos demais métodos, classifica a amostra em foco. |
| `/` | Busca uma classe. |
| `[` e `]` | Diminuem e aumentam o raio do pincel no traço livre. |
| `Ctrl+Z` | Desfaz a última classificação ou edição de geometria. Um traço inteiro conta como uma operação. |
| `Ctrl+F` | Busca um tile ou bloco pelo identificador da feição (FID). |
| `Espaço` | Exibe a imagem de referência enquanto a tecla estiver pressionada. |
| `G` | Abre o Google Earth no navegador, na posição da amostra, sem importar imagens para o QGIS. |

## Comparação de imagens e revisão

Combine camadas do projeto QGIS, rasters locais, serviços XYZ, Esri Wayback, WMS/WMTS e ArcGIS REST. Em **Comparar**, escolha uma referência e use **Lado a lado** para sincronizar os mapas. Para uma comparação temporal, inclua duas edições do [Esri Wayback](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#fontes/3).

A data de publicação de uma edição pode ser diferente da data de captura da imagem naquele local. Para consultar a captura no Esri World Imagery ou no Wayback, use o calendário em **Detalhes**. Se não houver data confirmada, marque **Sem data**. Se houver dúvida sobre a classe, marque **Revisar** e registre o motivo no comentário.

Em **Campanha → Revisar campanha**, filtre por **Pendentes**, **Marcadas para revisão** ou **Sem data**. Dê um clique duplo na linha para voltar à amostra e à fonte correspondentes.

**[Exercício de revisão de divergências](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#caso)** · No tile 9602, nove das 10.609 células receberam classes diferentes nas interpretações de Bing e Google. O guia permite localizar cada uma, alternar entre as classificações e consultar cenas independentes do Sentinel-2. Confira a data de cada cena no mapa.

## Como retomar ou reutilizar o trabalho

Para **continuar a inspeção**, use **Campanha → Abrir campanha** e selecione o `.fgi`. Ele guarda as amostras, as classificações e a posição em que você parou. Mantenha os arquivos de referência acessíveis.

Para **reutilizar as regras da campanha**, escolha **Campanha → Exportar configuração**. O modelo `.json` reúne o método, as classes, os atalhos da campanha e as fontes. O nome do intérprete, as preferências pessoais e as classificações ficam fora do modelo.

- O comando aparece com a campanha aberta, sem operações em andamento e com um modelo de até 2 MiB.
- Confira os caminhos locais antes de compartilhar o modelo. Para usá-lo, selecione **Campanha → Importar configuração**. Modelos importados por URL aceitam apenas fontes XYZ ou edições do Wayback.

Para **recuperar classificações de versões anteriores**, escolha **Campanha → Importar amostras do GeoPackage**. Use um `.gpkg` com uma única camada de polígonos e pelo menos uma das colunas `bing_class`, `esri_class` ou `google_class`. Salve a campanha em um novo `.fgi`. O arquivo original é preservado.

## Exportação dos resultados

Em **Campanha → Exportar resultados**, escolha a modalidade e a pasta de destino. O FGI cria uma subpasta exclusiva para cada exportação. [Simule a entrega no guia](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#guia/segment/6) para conferir quais arquivos serão gerados.

| Modalidade | Arquivos gerados |
| --- | --- |
| **Simplificada** (padrão) | Um único `inspecao.gpkg` com uma camada por fonte de imagem, pronto para abrir no QGIS. |
| **Completa** | Um ZIP com um GeoPackage por fonte, a tabela `inspecao.csv` e, para áreas, um GeoTIFF por fonte. Extraia o ZIP antes de abrir os arquivos. |
| **Personalizada** | Um GeoPackage único ou um por fonte, com opções de incluir CSV, gerar GeoTIFFs de áreas e compactar em ZIP. |

Nos GeoPackages e no CSV, cada registro corresponde a uma combinação de amostra (`sample_id`) e fonte (`source_id`). O campo `block_id` identifica o tile ou bloco. Para comparar duas fontes, localize o mesmo `sample_id` e confira `class_code` e `class_name`. As amostras pendentes também aparecem, com a classe em branco.

Na tabela CSV, `wkt` contém a geometria em texto e `crs` identifica o sistema de referência. Nos GeoTIFFs, cada pixel classificado recebe o valor de `raster_value` da classe. Os demais ficam sem dados (*NoData*).

## Aplicações e referências

Em [Aplicações do FGI](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#sobre/aplicacoes), reproduza o cálculo da proporção de pastagem cultivada e explore três áreas de Goiânia. Para praticar, baixe os arquivos GeoJSON com dez pontos da tabela do WRI e três feições do [mapa oficial do Atlas](https://siga.meioambiente.go.gov.br/atlas/). Os arquivos preservam os atributos de referência para conferência no QGIS. O [exemplo do Esri Wayback](https://lapig-ufg.github.io/qgis-fgi-plugin/?lang=pt#fontes/3) remete à comparação temporal de Rio Maria, no Pará.

- **Global Pasture Watch.** O FGI surgiu para apoiar o mapeamento global de pastagens. O LAPIG/UFG utilizou o complemento na produção de amostras de referência em parceria com o WRI e a OpenGeoHub. O [artigo de Parente e colaboradores](https://doi.org/10.1038/s41597-024-04139-6) descreve a classificação visual. O [caderno metodológico do WRI](https://github.com/wri/global-pasture-watch/blob/main/ggc-30m/README.md) e o [conjunto de amostras](https://doi.org/10.5281/zenodo.11281157) complementam a descrição.
- **Atlas dos Remanescentes de Vegetação do Estado de Goiás.** O LAPIG utilizou o FGI para selecionar amostras no projeto da UFG com a SEMAD-GO. O [trabalho de Falcão e colaboradores](https://proceedings.science/proceedings/sbsr-2025/paper/197346?lang=pt-br) descreve a interpretação das imagens para distinguir classes de vegetação nativa.

<a id="acknowledgements--funding"></a>

## Agradecimentos e financiamento

O FGI contou com o apoio do [WRI](https://www.wri.org/), do [LAPIG/UFG](https://lapig.iesa.ufg.br/), da [OpenGeoHub Foundation](https://opengeohub.org/) e do [IIASA](https://iiasa.ac.at/institute). O [Land & Carbon Lab](https://www.landcarbonlab.org/) financiou o trabalho por meio do [Global Pasture Watch](https://www.wri.org/events/2023/4/global-pasture-watch-mapping-monitoring-global-grasslands-livestock).

## Desenvolvimento e suporte

Na raiz do repositório, use `make package` para gerar `dist/qgis-fgi-plugin-5.0.0.zip`. Os comandos de empacotamento e teste executam `make guide` automaticamente. Na primeira execução, se não houver uma cópia local, esse comando baixa o guia com os vídeos (644 MiB), verifica o SHA-256 e extrai os arquivos em `docs/`. O ZIP de instalação inclui o guia sem os vídeos.

- `make test` executa a suíte com o Python do QGIS.
- `make test-qgis QGIS_VERSION=4.4.1` executa a suíte na imagem do QGIS para Docker.
- `make test-installed QGIS_VERSION=3.44.17` testa a instalação em um perfil temporário do QGIS no Docker.
- `make test-upgrade PREVIOUS_ZIP=/caminho/fgi-4.0.2.zip` testa a atualização no Docker. Substitua o caminho pelo do ZIP oficial da versão 4.0.2.

Tharles de Sousa Andrade, LAPIG/UFG. Contato pelo endereço [irtharles@gmail.com](mailto:irtharles@gmail.com).

Para [relatar um problema](https://github.com/lapig-ufg/qgis-fgi-plugin/issues), informe as versões do QGIS e do FGI, o sistema operacional, o método de inspeção e as ações necessárias para reproduzir o comportamento. Oculte credenciais e dados pessoais nas capturas e nos registros de erro.

O código do FGI é distribuído sob a [licença MIT](LICENSE). Os ícones seguem as [licenças do Lucide](img/lucide/LICENSE).
