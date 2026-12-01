# Política de validação científica

## Classes de evidência

A política executável está em
`rline_pipeline/policies/validation-policy-v1.json` e separa três perguntas:

| Classe | Gate? | Pergunta respondida | Limite da alegação |
|---|---:|---|---|
| regressão de software | sim | o código corrigido preservou um baseline aprovado dentro da tolerância? | compatibilidade e determinismo |
| intercomparação de modelos | não | onde e quanto AERMOD e RLINE diferem? | descrição; não equivalência |
| validação de campo | não, por enquanto | o modelo representa observações independentes? | descritiva até pré-registro |

T1–T4 verificam conclusão, cardinalidade, período, identidade dos inputs, merge
bijetivo, finitude e não negatividade. T5–T8 relatam resultados; não escolhem um
limiar depois de observar os quatro casos.

## Métricas reportadas

Para pares `A` (AERMOD) e `R` (RLINE):

- viés fracional: `FB = 2(mean(A)-mean(R))/(mean(A)+mean(R))`;
- erro fracional absoluto médio por par;
- `NMSE = mean((A-R)²)/(mean(A)mean(R))` quando definido;
- `FAC2`: fração dos pares positivos com `0,5 <= A/R <= 2`;
- correlação de Pearson e seu quadrado em `log10`, somente para pares positivos;
- mediana e percentil 95 de `abs(log10(A/R))`;
- FB entre os 25 maiores valores de cada série;
- contagem de pares zero/zero e de zero discordante.

Zeros são concentrações possíveis. O gráfico em escala logarítmica informa quantos
pares são positivos. A correlação em log e seu quadrado ficam indisponíveis com
menos de três pares positivos ou quando uma das séries é constante. O FAC2 usa
todos os pares positivos, inclusive quando há apenas um.
Correlação alta não exclui grande viés: multiplicar quase metade de uma série por
dez pode manter R²(log) alto; por isso nenhuma métrica isolada é usada como
evidência de validade.

Por exemplo, no caso histórico `caso1_referencia`, o R² global em log é
0,958. Os máximos do período são 48.966,6 µg/m³ no AERMOD e 154.045,2 µg/m³ no
RLINE. Para investigar essa diferença, localize as coordenadas dos dois picos
em `resumo.txt` de uma rodada nova. Compare **os dois valores na mesma linha**
de `receptores.csv` e verifique `sobre_pista`, a distância ao eixo e os avisos
de integração. Os máximos de dois modelos podem ocorrer em pontos diferentes.
Num mapa de vários casos, a mesma cor representa a mesma concentração na escala
compartilhada. Essa escala permite inspecionar o efeito da emissão e da largura
sem que cada mapa ajuste o contraste ao seu próprio máximo.

### Investigar um alerta de convergência

O RLINE corrigido guarda uma estimativa de concentração mesmo quando a
integração numérica termina sem atingir o critério de convergência. A mensagem
`numerical integrations did not converge` conta ocorrências por registro
meteorológico, receptor e fonte. Um mesmo receptor pode aparecer em várias
horas. A conferência das médias e dos hashes também pode passar nesse caso.

Para localizar as ocorrências, comece com uma rodada gerada e confira em
`resumo.txt` qual executável foi usado. Os comandos abaixo usam a variante
corrigida e o exemplo do guia. Execute-os na raiz do projeto.

```bash
caso=build/examples/meu-primeiro-teste/case
diagnostico=$(mktemp -d build/diagnostico-rline-XXXXXX)
cp "$caso/rodada_rline/"{Line_Source_Inputs,Source_Road,Receptor_Road}.txt "$diagnostico/"
```

Na cópia de `Line_Source_Inputs.txt` em `$diagnostico`, localize a pergunta
`Supress source/receptor proximity warnings?` e troque o valor da linha
seguinte de `'Y'` para `'N'`. Para examinar só os picos, mantenha as três
linhas de cabeçalho de `Receptor_Road.txt` e os registros com as coordenadas
escolhidas. Os índices do log seguem a ordem dessa cópia, a partir de 1.

```bash
RLINE_TIMEOUT_SECONDS=21600 bash scripts/run_rline.sh "$diagnostico" \
  build/rline-patched/RLINEv1_2_patched.x "$caso/rodada_rline/ONSITE.SFC"
grep -F 'integration did not converge for met/receptor/source' "$diagnostico"/logs/*.log
```

Cada linha encontrada fornece três índices e a estimativa de erro numérico.
Consulte o registro correspondente em `ONSITE.SFC`, a coordenada em
`Receptor_Road.txt` e a fonte em `Source_Road.txt`. Confira se a série
horária nos pontos escolhidos reproduz a rodada original e informe os avisos
junto com o pico ou a média que for divulgar. Um recorte só descreve os
receptores incluídos nele.

Na verificação local do caso canônico de 120 horas, repetimos o cálculo com
avisos detalhados nos 806 receptores. As 96.720 concentrações horárias
coincidiram com as da rodada original. As 286 integrações sem convergência
ocorreram em 32 receptores durante 104 horas distintas. Foram 278 ocorrências
na coluna X = 0 m e oito em X = 40 m, a distâncias de 20 a 300 m do eixo da
rodovia. Isso delimita quais médias de período incluem uma ou mais horas com
alerta. A repetição idêntica evidencia que o cálculo é reproduzível.

O pico do AERMOD ocorreu em (600, 0) m e o do RLINE em (800, 0) m. Os dois
pontos tiveram 120 horas sem alerta de não convergência. Mesmo assim, em
(800, 0) m, as médias foram 48.846,8 µg/m³ no AERMOD e 154.138,1 µg/m³ no
RLINE. A diferença entre modelos nesse ponto permanece relevante para a
interpretação.

### Ler os avisos do AERMOD

O `resumo.txt` também reproduz os avisos do AERMOD. Na rodada canônica
apareceram os seguintes códigos. Os controles originais e o relatório
completo ficam em `controles_aermod/RLINE_TEST.INP` e `rodada_aermod/RLINE_TEST.out`.

| Código | O que ocorreu no exemplo | O que conferir ao usar dados próprios |
|---|---|---|
| W205 | O modelo adotou zero para a elevação da fonte (`ZS`). | Confira a elevação da via e a referência vertical usada pelos receptores. |
| W214 | O AERMOD usou valores padrão de elevação para a grade `RCART`. | Verifique no relatório as elevações efetivamente usadas e compare-as com o terreno do estudo. |
| W531 | O controle informa `99999` em `SURFDATA` e `UAIRDATA`. Os campos correspondentes no cabeçalho de `ONSITE.SFC` estão vazios. | Confira as estações e suas identificações nos registros meteorológicos de origem. O exemplo usa dados sintéticos. |
| W403 | O modelo usou os dados de turbulência `SigA` e `SigW` com `ADJ_U*` desativado. | Confira a origem desses dados e as opções do processamento meteorológico antes de comparar rodadas. |

## Baselines e proveniência

Cada pasta em `casos/` possui `baseline-manifest.json`. O carregador canônico
verifica SHA-256 dos controles e resultados e liga explicitamente a meteorologia
compartilhada. Essas baselines usam o RLINE original histórico. Uma rodada nova
usa por padrão a variante corrigida e recebe manifesto de execução próprio.

A regressão em `scripts/scientific_regression.py` compara todas as chaves e
concentrações dos casos Example, CALTRANS, Idaho Falls e Raleigh. Os limites
atuais são limites de regressão definidos a partir da divergência observada da
correção local; não são critérios universais de desempenho ambiental.

## Validação com observações de campo

Antes de transformar os dados, fixe por escrito:

1. poluente, unidade, base temporal e período;
2. geometria, receptores, fundo e tratamento de valores ausentes;
3. fatores de emissão e conversões dimensionais;
4. métricas primárias, incerteza e critérios de aceitação;
5. análises de sensibilidade e exclusões permitidas.

Execute `make field-report` na raiz. Abra um dos três CSVs em
`build/reports/campo/` e filtre a coluna `incluido` por `True`. Cada linha
identifica um intervalo e um receptor. O arquivo `campo.json` registra as unidades,
as fórmulas, os hashes SHA-256 das fontes, as contagens e dois erros descritivos.
O viés é a média de **modelado menos observado**. O erro absoluto médio mede
o tamanho da diferença na unidade do experimento. Os cálculos usam as saídas
históricas distribuídas com cada experimento, sem subtrair um fundo adicional.

| Experimento | Como os valores são pareados e convertidos | Pares utilizados |
|---|---|---|
| CALTRANS, SF₆ | Cada registro de meteorologia corresponde a uma janela de 30 minutos na ordem do experimento. As duas contribuições direcionais usam os fatores NB e SB em mL/(km·s). A soma ponderada dividida por 1.000 dá ppt. O receptor no canteiro usa a média aritmética das quatro leituras LOC9–LOC12 e exige todas as quatro. | 360 de 392 |
| Idaho Falls, SF₆ | Pareamento por teste, bolsa de 15 minutos e distância em metros. Para os testes 1, 2, 3 e 5, multiplica-se a concentração unitária por 0,05, 0,04, 0,03 e 0,03 g/s, respectivamente. Divide-se por 54 m e pela densidade de 5,34 kg/m³ para obter ppb. | 212 de 217 |
| Raleigh, NO | Cada linha meteorológica representa 10 minutos. Mês, dia, hora, ordem dentro da hora e posição ORS1/ORS2 identificam as leituras. Multiplica-se a concentração unitária pelo tráfego em veículo-milha no intervalo, por 0,5 g/(veículo·km) e por 1,6 km/milha. Divide-se por 8 faixas, 1.000 m de extensão, 600 s e 1,34 kg/m³ para obter ppb. | 1.248 de 1.248 |

No CALTRANS, a meteorologia dos intervalos 38–40 indica 24 de fevereiro de
1982. A planilha indica 25, 26 e 27 de fevereiro. As duas datas permanecem no
CSV. Os 21 pares envolvidos ficam fora das métricas, assim como 11 leituras
ausentes em outros intervalos. Em Idaho Falls há cinco observações ausentes.
Um zero observado válido participa da comparação. Os manuais e as planilhas
originais acompanham o repositório. As conversões aparecem na seção
*Interpreting Results* de cada manual.
[CALTRANS, p. 2](../RLINE_v1_2.Evaluation_Data/Evaluation_data/CALTRANS_RLINE/README_RLINE_CALTRANS99.pdf#page=2) ·
[Idaho Falls, p. 2](../RLINE_v1_2.Evaluation_Data/Evaluation_data/IdahoFalls_RLINE/README_RLINE_IdahoFalls_Infinite.pdf#page=2) ·
[Raleigh, p. 2](../RLINE_v1_2.Evaluation_Data/Evaluation_data/Raleigh_RLINE/README_RLINE_Raleigh.pdf#page=2)

Receptores do mesmo intervalo compartilham meteorologia e emissão. Assim, o
número de pares descreve o volume da tabela e superestima o número de realizações
independentes quando usado como tamanho amostral. Idaho Falls seleciona períodos
de vento próximo à perpendicular e o experimento sem barreira. Para aplicar os
resultados a outro local, avalie separadamente a geometria, a estabilidade, o
fundo e a direção do vento.

## Painel de qualidade

`make quality-report` cria `build/reports/quality-summary.json`, validado pelo
schema `quality-summary-v2.schema.json`. O denominador oficial inclui os quatro
casos esperados. Um caso ausente ou adicional produz `fail`. Para inspecionar
um subconjunto, use `--case caso1_referencia`. Um subconjunto válido recebe
`partial`. A seção `inventory` mostra exatamente quais casos foram avaliados.

Na CI, a cobertura vem das linhas executadas em `rline_pipeline`. A regressão
científica verifica os quatro experimentos EPA, com indicadores independentes
para repetição determinística e conformidade com os resultados de referência.
Cada workflow publica o relatório de sua própria medição. Uma medição ausente
ou incompleta aparece como `null`. Para reunir os dois artefatos de um mesmo
checkout, execute na raiz e indique o SHA registrado na origem da cobertura.

```bash
python scripts/gerar_resumo_qualidade.py \
  --coverage build/reports/coverage.json --coverage-commit "$GITHUB_SHA" \
  --regression build/scientific-regression/scientific-regression-report.json
```

O relatório registra o commit, se a árvore tinha alterações locais e o hash
de cada artefato importado. Em uma execução local, substitua `$GITHUB_SHA`
pelo SHA completo da revisão em que a cobertura foi medida.

Metas desejadas para CI:

- 100% de casos estruturalmente válidos;
- 100% de manifests verificados;
- 100% de execuções repetidas determinísticas;
- 100% das regressões dentro da tolerância;
- pelo menos 90% de cobertura de linhas Python.

## Referências

- [EPA — Model Evaluation Guidance](https://nepis.epa.gov/Exe/ZyPURL.cgi?Dockey=P100BKID.TXT)
- [EPA — Meteorological Guidance](https://www.epa.gov/scram/air-modeling-meteorological-guidance)
- [EPA — 2024 Appendix W Final Rule](https://www.epa.gov/scram/2024-appendix-w-final-rule)
