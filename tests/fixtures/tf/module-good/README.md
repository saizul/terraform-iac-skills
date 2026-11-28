# web module

Creates an assets bucket and an optional web instance.

## Inputs

| Name | Description |
| --- | --- |
| name | Name prefix for every resource |
| create_instance | Whether to create the web instance |

## Outputs

| Name | Description |
| --- | --- |
| bucket_id | Name of the assets bucket |
| web_ip | Public IP of the web instance, or null |
