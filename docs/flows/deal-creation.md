# Flow: создание сделки

```mermaid
stateDiagram-v2
    [*] --> Idle
    Idle --> Step1_Role : User жмёт «Создать сделку»
    Step1_Role --> Step2_Amount : выбрал роль
    Step2_Amount --> Step3_Commission : ввёл валидную сумму
    Step2_Amount --> Step2_Amount : невалидная сумма → ошибка
    Step3_Commission --> Step4_Terms : выбрал долю комиссии
    Step4_Terms --> Step5_Preview : ввёл условия (>= 30 симв)
    Step5_Preview --> Step6_Final : нажал «Подтвердить»
    Step6_Final --> [*] : сделка создана, отправлен deeplink

    Step1_Role --> Cancelled : ❌ Отмена
    Step2_Amount --> Cancelled : ❌ Отмена
    Step3_Commission --> Cancelled : ❌ Отмена
    Step4_Terms --> Cancelled : ❌ Отмена
    Step5_Preview --> Cancelled : ❌ Отмена

    Step2_Amount --> Step1_Role : ⬅ Назад
    Step3_Commission --> Step2_Amount : ⬅ Назад
    Step4_Terms --> Step3_Commission : ⬅ Назад
    Step5_Preview --> Step4_Terms : ⬅ Назад

    Cancelled --> [*]
```

## Жизненный цикл сделки (после создания)

```mermaid
stateDiagram-v2
    [*] --> pending_partner : создана, ждём партнёра
    pending_partner --> accepted : партнёр вошёл по deeplink и принял
    pending_partner --> expired : 15 минут истекли
    pending_partner --> cancelled : создатель отменил
    accepted --> in_progress : одна из сторон подтвердила выполнение
    accepted --> disputed : открыт спор
    in_progress --> completed : обе стороны подтвердили
    in_progress --> disputed : открыт спор
    disputed --> completed : арбитр решил в пользу продавца
    disputed --> cancelled : арбитр решил в пользу покупателя / отмена
    completed --> [*]
    cancelled --> [*]
    expired --> [*]
```
